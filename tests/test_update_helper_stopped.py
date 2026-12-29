"""An update helper that is stopped or killed never leaves Kiboto stopped: a SIGTERM or SIGHUP is an
exception in the helper, so the version before is put back and started; a SIGKILL is caught by the
root service's look every minute. A second update while one runs is said as busy (409) across the
root service. A release folder never switched to goes, and pruning never counts one."""

import os
import signal
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend import door
from backend.services import host_door
from backend.services import native_update as nu

ROOT = Path(__file__).resolve().parents[1]
REAL_STOPS = nu._stops_bring_kiboto_back  # conftest stubs it: never this test process's signals


def _release(prefix, name):
    rel = Path(prefix) / "releases" / name
    rel.mkdir(parents=True)
    (rel / "requirements.lock").write_text("x==1\n")
    return str(rel)


@pytest.fixture
def box(tmp_path, monkeypatch):
    a, b = _release(tmp_path, "a"), _release(tmp_path, "b")
    nu.point_at(a, str(tmp_path))
    data = tmp_path / "data"
    data.mkdir()
    steps, results = [], []
    from backend.services import data_snapshot, self_updater

    monkeypatch.setattr(data_snapshot, "take_snapshot", lambda d, **k: steps.append("snapshot") or str(tmp_path / "s"))
    monkeypatch.setattr(data_snapshot, "restore_snapshot", lambda s, d: steps.append(f"restore {os.path.basename(s)}"))
    monkeypatch.setattr(self_updater, "write_update_result", lambda d, r, why="", **k: results.append((r, why)))
    monkeypatch.setattr(nu, "_keep_a_copy", lambda rel, d: None)

    def run(cmd, timeout=60, cwd=None, env=None):
        if cmd[1:2] == ["show"]:
            return 0, "0"
        cur = os.path.basename(os.path.realpath(tmp_path / "current"))
        steps.append(" ".join(cmd[:2]) + (f":{cur}" if cmd[1] == "start" else ""))
        return 0, ""

    return SimpleNamespace(prefix=str(tmp_path), a=a, b=b, data=str(data), steps=steps, results=results, run=run)


def _update(box, **m):
    return {
        "kind": "update",
        "to": box.b,
        "from": os.path.realpath(box.a),
        "earlier": "",
        "restore": "",
        "data_dir": box.data,
        "port": 8082,
        "image": "img",
        **m,
    }


# --- bug: a SIGTERM to the helper after it stopped Kiboto -------------------------------------------
CHILD = r"""
import os, sys, time
sys.path.insert(0, sys.argv[1])
from backend.services import native_update as nu
from backend.services import self_updater
prefix, log = sys.argv[2], sys.argv[3]
self_updater.write_update_result = lambda d, r, why="", **k: open(log, "a").write(f"result {r}\n")
def run(cmd, timeout=60, cwd=None, env=None):
    open(log, "a").write(" ".join(cmd[:2]) + "\n")
    return 0, ""
def work(m, prefix, run):
    open(os.path.join(prefix, "stopped"), "w").close()
    time.sleep(60)
getattr(nu, "_stops_bring_kiboto_back", lambda: None)()
m = {"kind": "update", "to": os.path.join(prefix, "releases", "b"), "from": os.path.join(prefix, "releases", "a"),
     "earlier": "", "restore": "", "data_dir": os.path.join(prefix, "data"), "port": 8082, "image": "img"}
nu._stopped_for(m, prefix, run, work)
"""


@pytest.mark.parametrize("sig", [signal.SIGTERM, signal.SIGHUP])
def test_a_helper_told_to_stop_after_kiboto_stopped_starts_it_again(tmp_path, sig):
    """`systemctl stop` of the helper's unit: the version before runs again at once, not only at the
    root service's next start. Run in a process of its own: the test process keeps its signals."""
    prefix = tmp_path / "opt"
    a, b = _release(prefix, "a"), _release(prefix, "b")
    nu.point_at(a, str(prefix))
    Path(b, nu.UNFINISHED).write_text("")
    (prefix / "data").mkdir()
    log = tmp_path / "log"
    env = {**os.environ, "TESTING": "1", "DATA_DIR": str(tmp_path / "kbdata")}
    child = subprocess.Popen([sys.executable, "-c", CHILD, str(ROOT), str(prefix), str(log)], env=env)
    try:
        end = time.monotonic() + 60
        while not (prefix / "stopped").exists():
            assert child.poll() is None, "the helper ended before it stopped Kiboto"
            assert time.monotonic() < end, "the helper never got to its work"
            time.sleep(0.05)
        child.send_signal(sig)
        child.wait(timeout=60)
    finally:
        if child.poll() is None:
            child.kill()
    said = log.read_text().splitlines()
    assert said[0] == "systemctl stop" and "systemctl start" in said and "result not_applied" in said
    assert not (prefix / nu.SWITCHING).exists()  # nothing left for the door to finish
    assert not os.path.exists(b)  # the folder never switched to went with it
    assert child.returncode == 128 + sig


def test_the_helper_listens_for_a_stop_and_a_second_one_does_not_cut_the_way_back(monkeypatch):
    set_to = {}
    monkeypatch.setattr(nu.signal, "signal", lambda sig, handler: set_to.__setitem__(sig, handler))
    REAL_STOPS()
    assert set_to == {signal.SIGTERM: nu._stop_as_an_error, signal.SIGHUP: nu._stop_as_an_error}
    with pytest.raises(SystemExit) as e:
        nu._stop_as_an_error(signal.SIGTERM, None)
    assert e.value.code == 128 + signal.SIGTERM
    assert set_to[signal.SIGTERM] is signal.SIG_IGN and set_to[signal.SIGHUP] is signal.SIG_IGN
    assert set_to[signal.SIGINT] is signal.SIG_IGN


@pytest.mark.parametrize("args, listens", [(["apply"], True), (["back"], True), (["finish"], True), (["x"], False)])
def test_only_the_helpers_entries_listen(monkeypatch, args, listens):
    heard = []
    monkeypatch.setattr(nu, "_stops_bring_kiboto_back", lambda: heard.append(1))
    monkeypatch.setattr(nu, "finish", lambda: "")
    nu.main(["x", *args])
    assert bool(heard) is listens


def test_a_stop_while_kiboto_was_being_stopped_starts_it_again(box):
    def stopped_here(cmd, timeout=60, **k):
        box.steps.append(" ".join(cmd[:2]))
        if cmd[:2] == ["systemctl", "stop"]:
            raise SystemExit(143)
        return 0, ""

    with pytest.raises(SystemExit):
        nu._stopped_for(_update(box), box.prefix, stopped_here, lambda m, p, r: "updated")
    assert box.steps[-1] == "systemctl start" and box.results[-1][0] == "not_applied"
    assert nu._marked(box.prefix) is None


def test_a_stop_after_the_result_was_recorded_keeps_the_new_version(box, monkeypatch):
    """Stopped while tidying up (old versions, images): the update held and is kept, Kiboto runs."""
    nu.point_at(box.b, box.prefix)

    def kept_then_stopped(m, prefix, run):
        nu._unmark(prefix)  # _kept records and unmarks, then prunes
        raise SystemExit(143)

    with pytest.raises(SystemExit):
        nu._stopped_for(_update(box), box.prefix, box.run, kept_then_stopped)
    assert os.path.basename(os.path.realpath(os.path.join(box.prefix, "current"))) == "b"
    assert box.steps[-1] == "systemctl start:b" and "restore s" not in box.steps


# --- bug: a SIGKILL: the root service looks every minute ---------------------------------------------
def test_the_root_service_looks_for_an_unfinished_update_every_minute(monkeypatch):
    slept, asked = [], []
    monkeypatch.setattr(host_door.time, "sleep", lambda s: slept.append(s))

    def after_cut_off():
        asked.append(1)
        if len(asked) == 2:
            raise RuntimeError("systemd-run is gone")
        return False

    monkeypatch.setattr(nu, "after_cut_off", after_cut_off)
    host_door.watch_unfinished_updates(rounds=3)
    assert slept == [60.0, 60.0, 60.0] and len(asked) == 3  # one that fails does not end the watch


def test_a_killed_helper_is_handed_over_once_its_lock_is_free(box):
    """What the watch finds: switching.json left and the lock free (the helper died); never while a
    helper holds the lock."""
    nu._mark(box.prefix, _update(box))
    ran = []
    run = lambda cmd, timeout=30: ran.append(cmd) or (0, "")  # noqa: E731
    held = nu._take_over(box.prefix)
    assert nu.after_cut_off(box.prefix, run) is False and ran == []
    nu._let_go(held)  # the helper was killed: the kernel lets go of its lock
    assert nu.after_cut_off(box.prefix, run) is True and ran[0][-1] == "finish"


def test_the_door_starts_its_watch(monkeypatch):
    names = []

    class Thread:
        def __init__(self, target, name, daemon):
            names.append(name)

        def start(self):
            pass

    monkeypatch.setattr(host_door.threading, "Thread", Thread)
    monkeypatch.delenv(door.IN_DOOR, raising=False)
    monkeypatch.setattr(host_door, "settle_at_start", lambda: [])
    monkeypatch.setattr(host_door, "serve", lambda: None)
    monkeypatch.setattr(host_door, "_admin_verifiers_at_start", lambda: None)
    from backend.services import web_user

    monkeypatch.setattr(web_user, "ensure_ptrace_scope", lambda **kw: True)
    monkeypatch.setattr(web_user, "ensure_elevation_marker", lambda: False)
    assert host_door.main() == 0
    assert "UpdateWatch" in names and "MachineForwarding" in names


# --- bug: busy across the root service -------------------------------------------------------------
@pytest.mark.parametrize("call", ["start", "start_back"])
def test_busy_in_the_root_service_is_busy_here(monkeypatch, call):
    def refused(op, here, **args):
        raise door.DoorError(nu.BUSY, "runtime").as_error()

    monkeypatch.setattr(door, "via", refused)
    with pytest.raises(nu.UpdateBusy, match="changing its own files"):
        if call == "start":
            nu.start("img", "9.9.9", "/var/lib/kiboto", 8082)
        else:
            nu.start_back("snap", "/var/lib/kiboto", 8082)


def test_another_failure_in_the_root_service_stays_a_failure(monkeypatch):
    def failed(op, here, **args):
        raise door.DoorError("the image is not signed", "value").as_error()

    monkeypatch.setattr(door, "via", failed)
    with pytest.raises(nu.UpdateFailed) as e:
        nu.start("img", "9.9.9", "/var/lib/kiboto", 8082)
    assert not isinstance(e.value, nu.UpdateBusy)


def test_a_second_update_through_the_root_service_is_answered_409(monkeypatch):
    import asyncio

    from starlette.exceptions import HTTPException

    from backend.api import system

    monkeypatch.setattr(system, "machines_first", lambda *a, **_kw: None)
    monkeypatch.setattr(door, "via", lambda op, here, **a: (_ for _ in ()).throw(RuntimeError(nu.BUSY)))
    with pytest.raises(HTTPException) as e:
        asyncio.run(system._apply_natively("img", "9.9.9", "stable", None))
    assert e.value.status_code == 409 and e.value.text["msg_key"] == "srv.kiboto_changing"


# --- bug: a release folder never switched to -------------------------------------------------------
def test_a_switch_cut_off_before_it_changed_version_removes_the_new_folder(box):
    nu._mark(box.prefix, _update(box))
    assert nu.finish(box.prefix, box.run) == "not_applied"
    assert not os.path.exists(box.b) and os.path.isdir(box.a)


def test_going_back_cut_off_never_removes_the_version_it_went_to(box):
    nu._mark(box.prefix, _update(box, kind="back"))
    assert nu.finish(box.prefix, box.run) == "not_reverted"
    assert os.path.isdir(box.b)


def test_a_failed_snapshot_removes_the_new_folder(box, monkeypatch):
    from backend.services import data_snapshot

    def no_room(d, **k):
        raise OSError("no room")

    monkeypatch.setattr(data_snapshot, "take_snapshot", no_room)
    assert nu.apply(box.b, box.data, 8082, "img", box.prefix, box.run) == "not_applied"
    assert not os.path.exists(box.b)


def test_a_folder_outside_the_releases_is_never_removed(box, tmp_path):
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    nu._drop_never_used(_update(box, to=str(elsewhere)), box.prefix)
    nu._drop_never_used(_update(box, to=box.a), box.prefix)  # the current one
    assert elsewhere.is_dir() and os.path.isdir(box.a)


def test_pruning_never_counts_a_folder_that_was_never_switched_to(tmp_path):
    rels = [_release(tmp_path, f"v{i}") for i in range(4)]
    for i, r in enumerate(rels):
        os.symlink(tmp_path / "venvs" / "k", os.path.join(r, "venv"))
        os.utime(r, (1000 + i, 1000 + i))
    nu.point_at(rels[2], str(tmp_path))
    nu.point_at(rels[3], str(tmp_path))  # v3 runs, v2 is the previous one
    left = _release(tmp_path, "v9-killed")  # made ready, its helper killed before the switch
    Path(left, nu.UNFINISHED).write_text("")
    os.symlink(tmp_path / "venvs" / "k", os.path.join(left, "venv"))
    os.utime(left, (2000, 2000))
    nu.prune(str(tmp_path), keep=3)
    assert sorted(os.listdir(tmp_path / "releases")) == ["v1", "v2", "v3"]  # v1 kept, the killed one gone


def test_a_version_made_ready_is_unfinished_until_it_is_switched_to(tmp_path, monkeypatch):
    rel = _release(tmp_path, "new")
    monkeypatch.setattr(nu, "extract", lambda image, dest: os.makedirs(dest))
    monkeypatch.setattr(nu, "_whole", lambda rel: None)
    monkeypatch.setattr(nu, "_not_too_old", lambda rel, *_a, **_kw: None)
    monkeypatch.setattr(nu, "venv_for", lambda rel, prefix, run: None)
    monkeypatch.setattr(nu, "add_missing_tools", lambda rel, run: [])
    monkeypatch.setattr(nu.time, "strftime", lambda f: "20261204")
    made = nu.prepare("img", "9.9.9", str(tmp_path), lambda *a, **k: (0, ""))
    assert os.path.exists(os.path.join(made, nu.UNFINISHED))
    nu.point_at(made, str(tmp_path))
    assert not os.path.exists(os.path.join(made, nu.UNFINISHED))
    assert os.path.isdir(rel)
