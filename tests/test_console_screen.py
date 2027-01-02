"""The machine's own screen on Kiboto OS: the mark and wordmark in block characters, where to open
Kiboto, the machine's state, the first sign-in code while it waits, the copy notice."""

import json
import os
import re
import time

from backend import first_run, runtime
from backend.services import console_screen as cs


def _text(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def _run(answers):
    seen = []

    def run(cmd):
        seen.append(cmd)
        return answers.get(cmd[0], (1, "", ""))

    return run, seen


ZPOOL = (0, "tank\tONLINE\t2100000000000\t7300000000000\nold\tDEGRADED\t100000000000\t400000000000\n", "")


def test_the_mark_and_the_wordmark_fit_the_grid():
    lines = [cs._ESCAPES.sub("", line) for line in cs.art()]
    assert len(lines) == 9 and all(len(line) >= 18 for line in lines)
    assert [len(line) for line in lines[3:8]] == [63] * 5  # mark, four spaces, the 41-column wordmark
    assert "Kiboto" not in lines[8]  # art() alone; the banner adds the version under the wordmark
    assert lines[0] == " " + "█" * 16 + " " == lines[8]  # the rounded corners
    assert set("".join(lines)) <= set(" █─■")  # the Terminus console font has no half blocks
    assert "\033[33m██" in cs.art()[3]  # the i's dot, amber
    assert "\033[33;46m■" in cs.art()[7]  # the drive tray's amber light on teal


def test_the_banner_names_the_address_the_state_and_fits_80_columns(tmp_path):
    run, _ = _run({"zpool": ZPOOL, "systemctl": (0, "active\n", "")})
    pools = [{"name": "tank", "fs_type": "zfs"}, {"name": "old", "fs_type": "zfs"}]
    text = cs.render(run=run, pools=pools, data_dir=str(tmp_path))
    plain = cs._ESCAPES.sub("", text)
    assert "https://\\n.local:8082" in plain and "https://\\4:8082" in plain
    assert re.search(r"tank\s+healthy\s+2\.1 TB of 7\.3 TB used", plain)
    assert re.search(r"old\s+degraded", plain) and "SSH            on" in plain
    assert "Everyday use is in the browser" in plain and "not checked yet" in plain
    assert all(cs.visible(line) <= 80 for line in text.split("\n"))
    assert set(re.findall(r"\\(.)", text)) <= {"n", "4"}  # agetty reads every other backslash too


def test_the_code_box_while_the_first_sign_in_waits(tmp_path):
    run, _ = _run({})
    text = cs.render("ABCD-EFGH-JKMN", run=run, pools=[], data_dir=str(tmp_path))
    plain = cs._ESCAPES.sub("", text)
    assert "ABCD-EFGH-JKMN" in plain and "sign in the first time as  admin" in plain
    box = [line for line in plain.split("\n") if line.startswith(("┌", "│", "└"))]
    assert len(box) == 7 and len({len(line) for line in box}) == 1  # one width, borders that meet
    assert len(text.split("\n")) <= 31  # with the prompt, 33 rows: a 1280 x 800 screen keeps the mark
    assert not [line for line in box if "\\" in line]  # agetty would put the address in and push the border out
    assert "no pool yet" in plain and "off   turn it on in Settings" in plain


def test_a_start_from_a_copy_says_so(tmp_path):
    run, _ = _run({})
    copy = {"name": "@kiboto-pre-2.1.1-x", "before": "2.1.1 (93e69b8)", "made_at": 1764471600.0}
    plain = cs._ESCAPES.sub("", cs.render(run=run, pools=[], copy=copy, data_dir=str(tmp_path)))
    assert "This start is from the copy made before Kiboto 2.1.1 (93e69b8)" in plain
    box = [line for line in plain.split("\n") if line.startswith(("┌", "│", "└"))]
    assert len(box) == 5 and {len(line) for line in box} == {cs.WIDTH}  # the date once pushed the border out
    assert " 2025, " in box[2] and "The system and settings are as they were then." in box[2]
    assert "Restart to return to the current system." in plain


def test_pools_without_zfs_and_pools_that_are_away(tmp_path):
    run, seen = _run({})
    rows = [
        {"name": "media", "fs_type": "btrfs", "mountpoint": "/"},
        {"name": "gone", "fs_type": "ext4", "mountpoint": str(tmp_path / "nowhere")},
        {"name": "usb", "fs_type": "ext4", "ejected": True},
    ]
    lines = [cs._ESCAPES.sub("", line) for line in cs.pool_lines(run, rows)]
    assert re.match(r"media\s+mounted\s+\S+ \w+ of \S+ \w+ used", lines[0])
    assert lines[1].split() == ["gone", "away"] and lines[2].split() == ["usb", "ejected"]
    assert seen == []  # no ZFS pool: zpool is not asked


def test_the_update_note(tmp_path):
    assert "not checked yet" in cs.updates_line(str(tmp_path))
    cs.note_update_check({"update_available": False, "latest_version": "2.1.1"}, data_dir=str(tmp_path))
    assert cs._ESCAPES.sub("", cs.updates_line(str(tmp_path))).startswith("up to date, checked")
    cs.note_update_check({"update_available": True, "latest_version": "2.1.2"}, data_dir=str(tmp_path))
    assert "Kiboto 2.1.2 is ready" in cs.updates_line(str(tmp_path))
    note = json.loads((tmp_path / cs.UPDATES_NOTE).read_text())
    assert "last checked" in cs.updates_line(str(tmp_path), now=note["checked_at"] + 4 * 86400)


def test_the_failed_update_note_fits_the_banner_and_recovers(tmp_path):
    cs.note_update_check({"update_available": True, "latest_version": "9.9.9", "error": ""}, data_dir=str(tmp_path))
    note = json.loads((tmp_path / cs.UPDATES_NOTE).read_text())
    assert note["failed"] is True and note["update_available"] is False and note["latest"] == ""
    for now in (note["checked_at"], note["checked_at"] + 4 * 86400):
        line = cs._ESCAPES.sub("", cs.updates_line(str(tmp_path), now=now))
        assert "check failed" in line and "up to date" not in line and "9.9.9" not in line
    run, _ = _run({"systemctl": (3, "inactive\n", "")})
    banner = cs._ESCAPES.sub("", cs.render(run=run, pools=[], data_dir=str(tmp_path)))
    assert max(len(line) for line in banner.splitlines()) <= 80
    shown = _settings_words()
    for place in re.findall(r"  .*\b(Settings, .+)$", banner, re.M):
        assert all(part in shown for part in place.split(", ")), place
    cs.note_update_check({"update_available": True, "latest_version": "2.1.2", "error": None}, data_dir=str(tmp_path))
    assert "Kiboto 2.1.2 is ready" in cs.updates_line(str(tmp_path))


def test_system_and_start_lines():
    assert cs.system_line().startswith("Debian ") and "kernel " in cs.system_line()
    started = cs.started_line()
    assert started == "" or re.fullmatch(r"\d\d \w{3} \d{4} \d\d:\d\d", started)


def test_written_only_on_a_managed_host_only_when_it_changed_and_root_only(tmp_path, monkeypatch):
    path = str(tmp_path / "issue.d" / "kiboto.issue")
    run, _ = _run({})
    monkeypatch.setattr(runtime, "managed_host", lambda: False)
    assert cs.write("", path=path, run=run) is False and not os.path.exists(path)
    monkeypatch.setattr(runtime, "managed_host", lambda: True)
    monkeypatch.setattr(cs, "pool_lines", lambda run, rows=None: [])
    assert cs.write("ABCD-EFGH-JKMN", path=path, run=run) is True
    assert os.stat(path).st_mode & 0o777 == 0o600 and "ABCD-EFGH-JKMN" in _text(path)
    assert cs.write("ABCD-EFGH-JKMN", path=path, run=run) is False  # the same: not written, not redrawn
    assert cs.write("", path=path, run=run) is True and "ABCD" not in _text(path)


def test_refresh_draws_again_only_after_a_change(tmp_path, monkeypatch):
    from backend import config

    monkeypatch.setattr(runtime, "managed_host", lambda: True)
    monkeypatch.setattr(first_run, "ISSUE", str(tmp_path / "kiboto.issue"))
    monkeypatch.setattr(config, "initial_password_file", lambda: str(tmp_path / "code"))
    monkeypatch.setattr(cs, "pool_lines", lambda run, rows=None: [])
    run, seen = _run({})
    monkeypatch.setattr(cs, "_run", run)
    (tmp_path / "code").write_text("ABCD-EFGH-JKMN\n")
    assert cs.refresh_here() is True and ["agetty", "--reload"] in seen
    seen.clear()
    assert cs.refresh_here() is False and ["agetty", "--reload"] not in seen
    assert "ABCD-EFGH-JKMN" in (tmp_path / "kiboto.issue").read_text()


def test_the_web_process_asks_the_door(monkeypatch):
    from backend import door

    asked = []
    monkeypatch.setattr(door, "via", lambda op, here, **a: asked.append(op))
    monkeypatch.setattr(runtime, "managed_host", lambda: False)
    cs.refresh()
    monkeypatch.setattr(runtime, "managed_host", lambda: True)
    cs.refresh()
    assert asked == ["console.refresh"]


def test_the_door_draws_the_banner_with_the_first_run_notice(monkeypatch):
    from backend.services import host_door

    assert host_door.OPERATIONS["console.refresh"].args == {}
    done = []
    monkeypatch.setattr(cs, "refresh_here", lambda: done.append("banner") or True)
    monkeypatch.setattr(first_run, "refresh_here", lambda: done.append("notice"))
    monkeypatch.setattr(first_run, "clear_here", lambda: done.append("clear"))
    host_door.OPERATIONS["firstrun.notice"].run()
    host_door.OPERATIONS["firstrun.clear"].run()
    assert host_door.OPERATIONS["console.refresh"].run() is True
    assert done == ["notice", "banner", "clear", "banner", "banner"]


def test_the_scheduler_keeps_it_current_every_quarter_hour(monkeypatch):
    from backend.services import scheduler

    calls = []
    monkeypatch.setattr(cs, "refresh", lambda: calls.append(1))
    monkeypatch.setitem(scheduler._CONSOLE, "at", 0.0)
    now = time.time()
    scheduler._maybe_refresh_console(now)
    scheduler._maybe_refresh_console(now + 60)
    scheduler._maybe_refresh_console(now + scheduler.CONSOLE_EVERY_SECS + 1)
    assert calls == [1, 1]


def test_an_unreadable_banner_is_written_anew(tmp_path):
    assert cs._read(str(tmp_path / "none")) is None
    assert cs._read(str(tmp_path)) is None  # a folder where the file should be: read as none


def test_the_files_kiboto_writes_name_the_pages_settings_has(tmp_path):
    """The SSH settings file sent people to "Network, This machine" too, and so did the network files."""
    from backend.services import host_basics

    shown = _settings_words()
    place = re.search(r"in Kiboto: Settings, (.+)\.$", host_basics.SIGN_IN_TEXT, re.M)
    assert place and all(part in shown for part in place.group(1).split(", "))
    managed = _text(os.path.join(os.path.dirname(__file__), "..", "backend", "hardware", "net", "managed.py"))
    assert managed.count("(Settings, Network)") == 3 and "Network, This machine" not in managed
    assert "Network" in shown


def _settings_words():
    """The names of the groups and pages Settings has today."""
    root = os.path.join(os.path.dirname(__file__), "..", "frontend", "src")
    words = dict(re.findall(r'^  "([^"]+)": "([^"]*)"', _text(os.path.join(root, "locales", "en.js")), re.M))
    html = _text(os.path.join(root, "windows", "management-window.html"))
    return {words.get(key, "") for key in re.findall(r'data-i18n="([^"]+)"', html)}


def test_the_pages_the_screen_names_are_the_ones_settings_has(tmp_path):
    """The screen sent people to pages that had moved ("Network, This machine"): each place it names
    is the label of a group and a page in Settings today."""
    shown = _settings_words()
    note = {"checked_at": time.time(), "update_available": True, "latest": "v9.9.9"}
    (tmp_path / cs.UPDATES_NOTE).write_text(json.dumps(note))
    run, _ = _run({"systemctl": (3, "inactive\n", "")})
    text = cs._ESCAPES.sub("", cs.render(run=run, pools=[], data_dir=str(tmp_path)))
    named = re.findall(r"  .*\b(Settings, .+)$", text, re.M)
    assert sorted(named) == ["Settings, Security, Remote shell (SSH)", "Settings, Storage", "Settings, System, Updates"]
    for place in named:
        assert all(part in shown for part in place.split(", ")), place
    assert max(len(line) for line in text.splitlines()) <= 80
