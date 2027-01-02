"""Going back at the console: one reading of the list, and only to the version that was named."""

import io
import subprocess
import sys
from pathlib import Path

import pytest

from backend.services import data_snapshot, package_work
from backend.services import native_update as nu
from tests.test_backname1_checked_release import KEPT, NEWER, NOW, OLD, box  # noqa: F401

CLI = Path(__file__).resolve().parent.parent / "packaging" / "kiboto-cli.sh"


@pytest.fixture
def console(box, monkeypatch):  # noqa: F811
    monkeypatch.setattr(package_work, "debian_at_work", lambda run: "")
    monkeypatch.setattr(nu, "data_key_first", lambda data_dir: None)
    monkeypatch.setattr(nu.time, "sleep", lambda s: None)
    box.revert = lambda run=None: nu.back_latest(str(box.data), str(box.prefix), run or box.run)
    box.shown = lambda name, run=None: nu.back_shown(str(box.data), name, str(box.prefix), run or box.run)
    box.handed = lambda: [c for c in box.ran if c[0] == "systemd-run"]
    return box


def _one_reading(monkeypatch, then):
    """After the first reading of the list the notes say something else."""
    real, reads = data_snapshot.list_snapshots, []

    def listed(data_dir):
        reads.append(data_dir)
        found = real(data_dir)
        then()
        return found

    monkeypatch.setattr(data_snapshot, "list_snapshots", listed)
    return reads


def test_the_console_goes_to_the_version_it_prints(console, monkeypatch, capsys):
    reads = _one_reading(monkeypatch, lambda: console.note(NEWER, from_release=OLD))
    assert console.revert() == 0 and len(reads) == 1
    assert "Going back to 2.1.5 (2222222)" in capsys.readouterr().out
    assert f"--setenv={nu.CHECKED_RELEASE}={KEPT}" in console.handed()[0]
    assert console.helper(console.handed()[0], monkeypatch) == "not_reverted" and console.went == []


def _only_the_old_one(console):
    console.note(NEWER, from_release=NOW)


@pytest.mark.parametrize(("typed", "goes"), [("yes\n", True), (" YES \n", True), ("y\n", False), ("", False)])
def test_a_version_below_the_floor_needs_a_typed_yes(console, monkeypatch, capsys, typed, goes):
    _only_the_old_one(console)
    monkeypatch.setattr(sys, "stdin", io.StringIO(typed))
    assert console.revert() == (0 if goes else 1)
    said = capsys.readouterr().out
    assert "2.1.2 (3333333) is older than 2.1.4" in said and "security faults" in said
    assert bool(console.handed()) is goes and ("Nothing was changed." in said) is not goes


def test_a_version_that_does_not_say_which_it_is_needs_it_too(console, monkeypatch, capsys):
    (console.prefix / "releases" / KEPT / "backend" / "__init__.py").write_text("")
    monkeypatch.setattr(sys, "stdin", io.StringIO("no\n"))
    assert console.revert() == 1 and "does not say which version it is" in capsys.readouterr().out


def test_a_version_above_the_floor_is_gone_back_to_without_a_question(console, monkeypatch):
    monkeypatch.setattr(sys, "stdin", None)
    assert console.revert() == 0


def test_a_second_going_back_still_works(console, monkeypatch):
    nu.point_at(str(console.prefix / "releases" / KEPT), str(console.prefix))  # gone back once: 2.1.6 is `previous`
    assert nu._previous(str(console.prefix)).endswith(NOW)
    monkeypatch.setattr(sys, "stdin", io.StringIO("yes\n"))
    assert console.revert() == 0 and f"--setenv={nu.CHECKED_RELEASE}={OLD}" in console.handed()[0]


@pytest.mark.parametrize("damaged", [False, True])
def test_second_rollback_uses_the_checked_console_helper(console, monkeypatch, damaged):
    # C launched the console after a rollback to B. Neither B nor the target A
    # knows how to carry current accounts and disk records through the restore.
    nu.point_at(str(console.prefix / "releases" / KEPT), str(console.prefix))
    driver = console.prefix / "releases" / NOW
    services = driver / "backend" / "services"
    services.mkdir()
    (services / "native_update.py").write_text("\n".join(UPDATE))
    (services / "data_snapshot.py").write_text("\n".join(SNAPSHOT))
    (driver / "venv" / "bin").mkdir()
    python = driver / "venv" / "bin" / "python"
    python.touch(mode=0o755)
    monkeypatch.setattr(nu, "__file__", str(services / "native_update.py"))
    monkeypatch.setattr(sys, "stdin", io.StringIO("yes\n"))
    if damaged:
        (services / "data_snapshot.py").unlink()
        assert console.revert() == 1 and not console.handed()
        return
    assert console.revert() == 0
    (cmd,) = console.handed()
    assert f"--setenv={nu.CHECKED_RELEASE}={OLD}" in cmd
    assert f"--working-directory={driver}" in cmd
    assert cmd[cmd.index("-m") - 1] == str(python)


def test_help_and_repair_gets_the_version_it_showed(console, monkeypatch, capsys):
    monkeypatch.setattr(sys, "stdin", None)  # it asks nothing
    reads = _one_reading(monkeypatch, lambda: None)
    assert console.shown(KEPT) == 0 and len(reads) == 1 and capsys.readouterr().out == ""
    assert console.helper(console.handed()[0], monkeypatch) == "reverted" and console.went == [KEPT]


@pytest.mark.parametrize("name", [OLD, NOW, "2.1.5", "", "../x"])
def test_the_name_only_compares_and_never_chooses(console, capsys, name):
    assert console.shown(name) == nu.NOT_BEGUN == 3
    assert "not the one that was shown" in capsys.readouterr().out and console.handed() == []


def test_help_and_repair_asked_the_password_so_an_older_version_is_not_asked_about(console):
    _only_the_old_one(console)
    assert console.shown(OLD) == 0


def test_its_three_answers(console, capsys, monkeypatch):
    def answers(code, *units):
        said = {"systemd-run": iter([(code, "said so")]), "systemctl": iter(units)}
        return lambda cmd, timeout=60, **k: next(said[cmd[0]]) if cmd[0] in said else (0, "")

    def lock(text=None):
        path = console.prefix / nu.LOCK
        return path.read_text() if text is None else path.write_text(text)

    none, there, gave_up = (0, "not-found\n"), (0, "loaded\n"), (1, "Failed to get properties: Connection timed out")
    assert console.shown(KEPT, answers(127)) == 3  # there is no systemd-run at all
    for code in (1, 124):  # systemd says twice that it knows no such unit
        assert console.shown(KEPT, answers(code, none, none)) == 3 and lock() == ""
        assert "could not be handed over: said so" in capsys.readouterr().out
        for units in ((there,), (gave_up,), (none, there), (none, gave_up)):
            assert console.shown(KEPT, answers(code, *units)) == 1
            assert "it is not known whether going back began" in capsys.readouterr().out
            assert lock().startswith("handed ")  # no update begins beside a helper that may come
            assert console.shown(KEPT) == 3 and nu.BUSY in capsys.readouterr().out
            lock("")
    assert console.revert(answers(1, there)) == 1 and "It is not known whether" in capsys.readouterr().out
    lock("")
    monkeypatch.setattr(package_work, "debian_at_work", lambda run: "Debian's packages are being changed.")
    assert console.shown(KEPT) == 3 and capsys.readouterr().out == "Debian's packages are being changed.\n"
    monkeypatch.setattr(nu, "_begin_back", lambda *a: (_ for _ in ()).throw(OSError("no room")))
    with pytest.raises(OSError):  # anything else ends as python ends it: no answer
        console.shown(KEPT)


def test_the_helpers_entry_for_help_and_repair(monkeypatch):
    seen = []
    monkeypatch.setattr(nu, "back_shown", lambda *a: seen.append(a) or 3)
    assert nu.main(["x", "back-shown", "/data", KEPT]) == 3 and seen == [("/data", KEPT)]


UPDATE = ("def _root_for_older", '"back-latest"', '"recovery_pending"', nu.CHECKED_RELEASE)
SNAPSHOT = ("protect=protect", "signin_carry", "records_carry")


def _cli(tmp_path, *args, missing="", legacy=False, broken=False):
    """kiboto-cli.sh with its folders in a test's own, the running version and the one before both there."""
    root = tmp_path / "root"
    log = tmp_path / "log"
    for name in ("now", "before"):
        rel = root / "opt" / "releases" / name
        (rel / "venv" / "bin").mkdir(parents=True)
        python = rel / "venv" / "bin" / "python"
        python.write_text(f'#!/bin/sh\necho "{name}: $*" >> "{log}"\nexit 3\n')
        python.chmod(0o755)
        (rel / "backend" / "services").mkdir(parents=True)
        services = rel / "backend" / "services"
        for filename, markers in (("native_update.py", UPDATE), ("data_snapshot.py", SNAPSHOT)):
            words = list(markers)
            if filename == "native_update.py":
                words.append("def _rollback_driver")
            if name == "before":
                words = [w for w in words if w != missing]
                if legacy:  # 2.1.6 supported the command before it could keep today's records
                    words = ['"back-latest"'] if filename == "native_update.py" else []
            (services / filename).write_text("\n".join(words))
        if broken == "venv" and name == "now":
            python.unlink()
        elif broken and name == "now":
            (services / "native_update.py").unlink()
    (root / "opt" / "current").symlink_to(root / "opt" / "releases" / "now")
    (root / "opt" / "previous").write_text(str(root / "opt" / "releases" / "before"))
    (root / "data").mkdir()
    text = CLI.read_text().replace("/opt/kiboto", str(root / "opt")).replace("/var/lib/kiboto", str(root / "data"))
    text = text.replace("/etc/kiboto/kiboto.env", str(root / "none")).replace('[ "$(id -u)" = 0 ]', "true")
    (tmp_path / "cli.sh").write_text(text)
    res = subprocess.run(["sh", str(tmp_path / "cli.sh"), *args], capture_output=True, text=True)
    return res.returncode, log.read_text() if log.exists() else "", str(root / "data")


def test_the_script_asks_the_running_version_for_help_and_repair(tmp_path):
    code, ran, data = _cli(tmp_path, "revert", f"--shown={KEPT}")
    assert code == 3 and ran == f"now: -m backend.services.native_update back-shown {data} {KEPT}\n"


def test_the_typed_command_still_uses_the_version_before(tmp_path):
    code, ran, data = _cli(tmp_path, "revert")
    assert ran == f"before: -m backend.services.native_update back-latest {data}\n"


@pytest.mark.parametrize("missing", [*UPDATE, *SNAPSHOT])
def test_console_and_web_reject_the_same_incomplete_helpers(tmp_path, missing):
    _, ran, data = _cli(tmp_path, "revert", missing=missing)
    prefix = tmp_path / "root/opt"
    assert nu._code_for_going_back({"from_release": "before"}, str(prefix)) == str((prefix / "current").resolve())
    assert ran == f"now: -m backend.services.native_update back-latest {data}\n"


def test_legacy_216_cannot_run_the_rollback(tmp_path):
    _, ran, data = _cli(tmp_path, "revert", legacy=True)
    assert ran == f"now: -m backend.services.native_update back-latest {data}\n"


def test_no_legacy_fallback_when_current_is_broken(tmp_path):
    assert _cli(tmp_path, "revert", legacy=True, broken=True)[:2] == (1, "")


def test_help_cannot_delegate_a_named_revert_when_current_is_broken(tmp_path):
    assert _cli(tmp_path, "revert", f"--shown={KEPT}", broken=True)[:2] == (nu.NOT_BEGUN, "")


@pytest.mark.parametrize("broken", ["updater", "venv"])
def test_compatible_release_can_still_rescue_a_broken_current(tmp_path, broken):
    _, ran, data = _cli(tmp_path, "revert", broken=broken)
    assert ran == f"before: -m backend.services.native_update back-latest {data}\n"


def test_the_script_takes_no_other_word_after_revert(tmp_path):
    assert _cli(tmp_path, "revert", KEPT)[:2] == (2, "")


def test_previous_driver_without_safe_fallback_cannot_rescue_broken_current(tmp_path):
    assert _cli(tmp_path, "revert", missing="def _rollback_driver", broken=True)[:2] == (1, "")
