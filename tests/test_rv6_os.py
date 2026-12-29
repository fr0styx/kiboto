"""Kiboto OS: one update at a time, an update never leaves Kiboto stopped, trials that a restart cut
short are settled at the door's start, the firewall's turn-on is a trial and loads before the
network, checked network values, the certificate pair, SSH passwords after the first sign-in, and
the erase and replace plans."""

import json
import os
from types import SimpleNamespace

import pytest

from backend import door
from backend.hardware.net import managed
from backend.services import firewall, host_basics, host_door
from backend.services import native_update as nu

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _release(tmp_path, name):
    rel = tmp_path / "releases" / name
    rel.mkdir(parents=True)
    (rel / "requirements.lock").write_text("x==1\n")
    return str(rel)


@pytest.fixture
def box(tmp_path, monkeypatch):
    """Version a runs, b is ready; records the helper's steps and results."""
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
        if cmd[:2] == ["systemctl", "start"] and cmd[-1] == nu.SERVICE:
            assert not (tmp_path / nu.RESTORING).exists(), "web start while data is being restored"
        if cmd[1:2] == ["show"]:
            return 0, "0"
        cur = os.path.basename(os.path.realpath(tmp_path / "current"))
        steps.append(" ".join(cmd[:2]) + (f":{cur}" if cmd[1] == "start" else ""))
        return 0, ""

    return SimpleNamespace(prefix=str(tmp_path), a=a, b=b, data=str(data), steps=steps, results=results, run=run)


# --- one update at a time (item 1) ---------------------------------------------------------------------
def test_a_second_update_is_refused_while_one_is_made_ready(tmp_path):
    with nu._update_lock(str(tmp_path)), pytest.raises(nu.UpdateBusy, match="changing its own files"):
        nu.start("img", "9.9.9", "/var/lib/kiboto", 8082, str(tmp_path), lambda *a, **k: (0, ""))


def test_going_back_is_refused_while_an_update_is_made_ready(tmp_path, monkeypatch):
    from backend.services import data_snapshot

    monkeypatch.setattr(
        data_snapshot,
        "list_snapshots",
        lambda d: [{"id": "s1", "path": "/snap/s1", "kind": "update", "from_release": "a"}],
    )
    (tmp_path / "releases" / "a").mkdir(parents=True)
    (tmp_path / "releases" / "a" / "venv").symlink_to(tmp_path)
    ran = []
    with nu._update_lock(str(tmp_path)), pytest.raises(nu.UpdateBusy):
        nu.start_back("s1", "/d", 8082, str(tmp_path), lambda cmd, timeout=30: ran.append(cmd) or (0, ""))
    assert ran == []


def test_the_lock_is_in_the_given_folder_and_only_roots(tmp_path):
    with nu._update_lock(str(tmp_path)):
        assert oct(os.stat(tmp_path / nu.LOCK).st_mode & 0o777) == "0o600"
    with pytest.raises(nu.UpdateFailed, match="lock could not be opened"):
        nu._open_lock(str(tmp_path / "missing"))


def test_the_helper_holds_the_lock_for_its_whole_run(box, monkeypatch):
    seen = []

    def healthy(port, **k):  # the middle of the helper's run: a new update is refused
        with pytest.raises(nu.UpdateBusy):
            nu.start("img", "9.9.9", box.data, 8082, box.prefix, box.run)
        seen.append("refused")
        return True, "ok for 20 s"

    monkeypatch.setattr(nu, "healthy", healthy)
    monkeypatch.setattr(nu, "door_runs", lambda rel: (True, ""))
    assert nu.apply(box.b, box.data, 8082, "img", box.prefix, box.run) == "updated"
    assert seen == ["refused"]
    with nu._update_lock(box.prefix):  # and let go once it ended
        pass


def test_a_helper_that_cannot_take_the_lock_changes_nothing(box, monkeypatch):
    monkeypatch.setattr(nu, "_take_over", lambda prefix: None)
    assert nu.apply(box.b, box.data, 8082, "img", box.prefix, box.run) == "not_applied"
    assert box.steps == [] and box.results == [("not_applied", nu.BUSY)]
    assert not os.path.exists(box.b)  # its files went; the running version's stay
    snap = tmp_snapshot(box, "a")
    assert nu.back(snap, box.data, 8082, box.prefix, box.run) == "not_reverted"
    assert box.steps == []


def tmp_snapshot(box, release):
    snap = os.path.join(box.data, "backups", "pre-update", "s1")
    os.makedirs(snap, exist_ok=True)
    with open(os.path.join(snap, "manifest.json"), "w") as f:
        json.dump({"from_release": release, "kind": "update"}, f)
    return snap


def test_the_helper_waits_for_the_door_to_let_go(tmp_path):
    fd = nu._open_lock(str(tmp_path))
    assert nu._try_lock(fd)
    assert nu._take_over(str(tmp_path), wait=0.05, sleep=lambda s: None) is None
    os.close(fd)
    held = nu._take_over(str(tmp_path), wait=0.05)
    assert held is not None and nu._note(held).startswith("helper ")
    nu._let_go(held)


def test_the_note_of_a_hand_over_holds_for_a_while_only():
    assert nu._handed("handed 1000\n", 1000 + nu.HANDOVER_SECS - 1)
    assert not nu._handed("handed 1000\n", 1000 + nu.HANDOVER_SECS + 1)
    assert not nu._handed("helper 42\n", 1000) and not nu._handed("handed soon", 1000)


def test_a_failure_while_getting_ready_is_recorded_for_a_page_that_stopped_waiting(tmp_path, monkeypatch):
    seen = []
    monkeypatch.setattr(nu, "_record", lambda d, r, why="", **k: seen.append((r, why)))

    def broken(*a, **k):
        raise nu.UpdateFailed("its Python packages could not be installed")

    monkeypatch.setattr(nu, "prepare", broken)
    with pytest.raises(nu.UpdateFailed):
        nu.start("img", "9.9.9", "/d", 8082, str(tmp_path), lambda *a, **k: (0, ""))
    assert seen == [("not_applied", "its Python packages could not be installed")]
    with nu._update_lock(str(tmp_path)):  # and the lock is free again
        pass


def test_a_door_that_did_not_answer_in_time_is_still_getting_ready(monkeypatch):
    monkeypatch.setattr(door, "available", lambda sock=None: True)

    def lost(op, **a):
        raise door.DoorLost("the door did not finish answering (TimeoutError)")

    monkeypatch.setattr(door, "call", lost)
    with pytest.raises(nu.StillGettingReady):
        nu.start("img", "9.9.9", "/d", 8082)
    assert isinstance(door.DoorLost("x").as_error(), door.DoorLost)


def test_the_door_client_says_a_lost_answer_apart(monkeypatch, tmp_path):
    class Sock:
        def __init__(self, *a):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def settimeout(self, t):
            pass

        def connect(self, path):
            pass

    def slow(s, request):
        raise TimeoutError("timed out")

    monkeypatch.setattr(door.socket, "socket", Sock)
    monkeypatch.setattr(door, "_exchange", slow)
    with pytest.raises(door.DoorLost, match="did not finish answering"):
        door.call("update.start", image="i", version="v")


def test_the_update_route_says_still_getting_ready_and_busy(monkeypatch):
    import asyncio

    from starlette.exceptions import HTTPException

    from backend.api import system

    monkeypatch.setattr(system, "machines_first", lambda *a, **_kw: None)

    def still(*a, **_kw):
        raise nu.StillGettingReady("lost")

    monkeypatch.setattr(nu, "start", still)
    out = asyncio.run(system._apply_natively("img", "9.9.9", "stable", None))
    assert out["status"] == "preparing" and out["since"] > 0 and "still getting the update ready" in out["message"]

    def busy(*a, **_kw):
        raise nu.UpdateBusy(nu.BUSY)

    monkeypatch.setattr(nu, "start", busy)
    with pytest.raises(HTTPException) as e:
        asyncio.run(system._apply_natively("img", "9.9.9", "stable", None))
    assert e.value.status_code == 409


# --- never left stopped, and a switch the machine stopped in the middle of (item 5) -------------------
def test_an_error_after_kiboto_stopped_starts_it_again_and_says_so(box, monkeypatch):
    def broken(rel, data_dir):
        raise KeyError("boot copy")

    monkeypatch.setattr(nu, "_keep_a_copy", broken)
    with pytest.raises(KeyError):
        nu.apply(box.b, box.data, 8082, "img", box.prefix, box.run)
    assert box.steps[-1] == "systemctl start:a"
    assert box.results[-1][0] == "not_applied" and "stopped part way" in box.results[-1][1]
    assert not os.path.exists(os.path.join(box.prefix, nu.SWITCHING))


def test_an_error_after_the_switch_puts_the_version_before_back(box, monkeypatch):
    tries = []

    def broken(rel, run):  # only the first time: putting the version before back works
        tries.append(rel)
        if len(tries) == 1:
            raise TypeError("unit files")

    monkeypatch.setattr(nu, "_door_follows", broken)
    with pytest.raises(TypeError):
        nu.apply(box.b, box.data, 8082, "img", box.prefix, box.run)
    assert os.path.basename(os.path.realpath(os.path.join(box.prefix, "current"))) == "a"
    assert "restore s" in box.steps and box.steps[-1] == "systemctl start:a"
    assert box.results[-1][0] == "rolled_back"


def test_the_record_of_the_switch_is_there_only_while_it_runs(box, monkeypatch):
    seen = []
    monkeypatch.setattr(nu, "healthy", lambda port, **k: seen.append(nu._marked(box.prefix)) or (True, "ok"))
    monkeypatch.setattr(nu, "door_runs", lambda rel: (True, ""))
    nu.apply(box.b, box.data, 8082, "img", box.prefix, box.run)
    assert seen[0]["kind"] == "update" and seen[0]["from"] == os.path.realpath(box.a) and seen[0]["restore"]
    assert nu._marked(box.prefix) is None


def _cut_off(box, m):
    nu._mark(
        box.prefix,
        {
            "kind": "update",
            "to": box.b,
            "from": os.path.realpath(box.a),
            "earlier": "",
            "restore": "",
            "data_dir": box.data,
            "port": 8082,
            "image": "img",
            **m,
        },
    )


def test_the_door_hands_an_unfinished_switch_to_a_helper_unless_one_runs(box):
    assert nu.after_cut_off(box.prefix, box.run) is False  # nothing unfinished
    _cut_off(box, {})
    ran = []
    run = lambda cmd, timeout=30: ran.append(cmd) or (0, "")  # noqa: E731
    held = nu._take_over(box.prefix)  # the helper of an update runs (it restarted the door)
    assert nu.after_cut_off(box.prefix, run) is False and ran == []
    nu._let_go(held)
    assert nu.after_cut_off(box.prefix, run) is True
    assert ran[0][:2] == ["systemd-run", "--no-block"] and ran[0][-1] == "finish"
    with pytest.raises(nu.UpdateBusy):  # the finishing helper is on its way
        with nu._update_lock(box.prefix):
            pass
    assert nu.after_cut_off(box.prefix, lambda cmd, timeout=30: (1, "no")) is False


def test_a_switch_cut_off_before_the_version_changed_starts_the_one_before(box):
    _cut_off(box, {"restore": "/snap/s"})
    assert nu.finish(box.prefix, box.run) == "not_applied"
    assert box.steps == ["systemctl reset-failed", "systemctl start:a"]  # no data put back, no stop
    assert nu._marked(box.prefix) is None


def test_a_switch_cut_off_after_the_version_changed_stays_when_it_holds(box, monkeypatch):
    nu.point_at(box.b, box.prefix)
    _cut_off(box, {"restore": "/snap/s"})
    monkeypatch.setattr(nu, "healthy", lambda port, **k: (True, "ok for 20 s"))
    monkeypatch.setattr(nu, "door_runs", lambda rel: (True, ""))
    monkeypatch.setattr(nu, "prune", lambda prefix: None)
    monkeypatch.setattr(nu, "forget_images", lambda **_kw: [])
    assert nu.finish(box.prefix, box.run) == "updated"
    assert box.results == [("updated", "ok for 20 s")] and nu._marked(box.prefix) is None


def test_a_switch_cut_off_after_the_version_changed_goes_back_when_it_does_not_hold(box, monkeypatch):
    nu.point_at(box.b, box.prefix)
    _cut_off(box, {"restore": "/snap/s"})
    monkeypatch.setattr(nu, "healthy", lambda port, **k: (False, "the new version did not answer"))
    assert nu.finish(box.prefix, box.run) == "rolled_back"
    assert os.path.basename(os.path.realpath(os.path.join(box.prefix, "current"))) == "a"
    assert "restore s" in box.steps and box.steps[-1] == "systemctl start:a"
    assert "machine stopped during the switch" in box.results[-1][1]


def test_going_back_cut_off_after_older_data_came_in_puts_todays_back(box):
    _cut_off(box, {"kind": "back", "to": box.b, "restore": "/snap/today", "data_changed": True})
    assert nu.finish(box.prefix, box.run) == "not_reverted"
    assert "restore today" in box.steps


@pytest.mark.parametrize("cut", ["before_link", "after_link"])
def test_an_interrupted_rollback_cannot_accept_the_failed_release(box, monkeypatch, cut):
    nu.point_at(box.b, box.prefix)
    _cut_off(box, {"restore": "/snap/s", "earlier": "/older"})
    marker = nu._marked(box.prefix)
    point_at = nu.point_at

    def interrupt(rel, prefix):
        if cut == "after_link":
            point_at(rel, prefix)
        raise InterruptedError("power cut")

    with monkeypatch.context() as patch, pytest.raises(InterruptedError):
        patch.setattr(nu, "point_at", interrupt)
        nu._undo(marker, "failed", box.prefix, box.run)
    assert "restore s" in box.steps
    assert os.path.exists(os.path.join(box.prefix, nu.RESTORING))
    monkeypatch.setattr(nu, "healthy", lambda *a, **k: pytest.fail("the failed candidate was tried again"))
    assert nu.finish(box.prefix, box.run) == "rolled_back"
    assert os.path.realpath(os.path.join(box.prefix, "current")) == box.a
    assert nu._previous(box.prefix) == "/older"
    assert box.steps.count("restore s") == (2 if cut == "before_link" else 1)
    assert box.steps[-1] == "systemctl start:a" and not os.path.exists(box.b)
    assert nu.finish(box.prefix, box.run) == ""


def test_only_an_incomplete_restore_defers_web_start_and_the_door_stays_available(box, tmp_path, monkeypatch):
    with open(os.path.join(ROOT, "packaging", nu.SERVICE), encoding="utf-8") as f:
        unit = f.read().split("[Service]")[0]
    conditions = [line for line in unit.splitlines() if line.startswith("ConditionPathExists=")]
    assert conditions == [f"ConditionPathExists=|!{nu.PREFIX}/{name}" for name in (nu.SWITCHING, nu.RESTORING)]
    with open(os.path.join(ROOT, "packaging", "kiboto-door.service"), encoding="utf-8") as f:
        assert nu.RESTORING not in f.read()
    # A stale guard with no pending switch cannot prevent the next update's health check.
    (tmp_path / nu.RESTORING).write_text("true")
    monkeypatch.setattr(nu, "healthy", lambda *a, **k: (True, "ok"))
    monkeypatch.setattr(nu, "door_runs", lambda rel: (True, ""))
    assert nu.apply(box.b, box.data, 8082, "img", box.prefix, box.run) == "updated"
    assert not (tmp_path / nu.RESTORING).exists()


def test_failed_copy_keeps_boot_guard_until_a_retry_succeeds(box, tmp_path, monkeypatch):
    from backend.services import data_snapshot

    def failed(source, dest):
        assert (tmp_path / nu.RESTORING).is_file() and nu._marked(box.prefix)
        box.steps.append("copy failed")
        raise OSError("disk full")

    with monkeypatch.context() as patch:
        patch.setattr(data_snapshot, "restore_snapshot", failed)
        assert nu.back(tmp_snapshot(box, "b"), box.data, 8082, box.prefix, box.run) == "recovery_pending"
    assert box.steps.count("copy failed") == 2
    assert (tmp_path / nu.RESTORING).is_file() and nu._marked(box.prefix)
    assert nu.finish(box.prefix, box.run) == "not_reverted"
    assert box.steps[-1] == "systemctl start:a"
    assert not (tmp_path / nu.RESTORING).exists() and nu._marked(box.prefix) is None


def test_power_cut_after_revert_link_allows_the_completed_copy_to_start(box, tmp_path, monkeypatch):
    nu.point_at(box.b, box.prefix)
    _cut_off(box, {"kind": "back", "restore": "/snap/today", "data_changed": True})
    (tmp_path / nu.RESTORING).write_text("true")
    monkeypatch.setattr(nu, "healthy", lambda *a, **k: (True, "ok"))
    assert nu.finish(box.prefix, box.run) == "reverted"
    assert not (tmp_path / nu.RESTORING).exists()
    assert box.steps == ["systemctl start:b"]


def test_a_partial_restore_during_revert_recovers_todays_data_before_restart(box, monkeypatch):
    from backend.services import data_snapshot

    snapshot = tmp_snapshot(box, "b")

    def restore(source, destination):
        if source == snapshot:
            box.steps.append("partial restore")
            raise OSError("unreadable file")
        box.steps.append("recovered " + os.path.basename(source))

    monkeypatch.setattr(data_snapshot, "restore_snapshot", restore)
    assert nu.back(snapshot, box.data, 8082, box.prefix, box.run) == "not_reverted"
    assert box.steps.index("partial restore") < box.steps.index("recovered s") < box.steps.index("systemctl start:a")
    assert "unreadable file" in box.results[-1][1] and nu._marked(box.prefix) is None


def test_finishing_with_nothing_left_does_nothing(box, monkeypatch):
    assert nu.finish(box.prefix, box.run) == ""
    monkeypatch.setattr(nu, "_take_over", lambda prefix: None)
    assert nu.finish(box.prefix, box.run) == ""


def test_a_record_that_is_not_one_is_not_used(tmp_path):
    (tmp_path / nu.SWITCHING).write_text('{"kind": "rm -rf", "port": 1}')
    assert nu._marked(str(tmp_path)) is None
    (tmp_path / nu.SWITCHING).write_text("{")
    assert nu._marked(str(tmp_path)) is None


def test_the_finish_entry(monkeypatch, capsys):
    monkeypatch.setattr(nu, "finish", lambda: "")
    assert nu.main(["x", "finish"]) == 0 and "nothing to finish" in capsys.readouterr().out
    monkeypatch.setattr(nu, "finish", lambda: "rolled_back")
    assert nu.main(["x", "finish"]) == 1


# --- going back only to a release by its name (item 7) ------------------------------------------------
@pytest.mark.parametrize("name", [".", "..", "", "a/../..", "../etc"])
def test_going_back_takes_only_a_release_folder_by_its_name(box, name):
    snap = tmp_snapshot(box, name)
    assert nu.back(snap, box.data, 8082, box.prefix, box.run) == "not_reverted"
    assert box.steps == [] and "no longer here" in box.results[-1][1]


def test_a_link_out_of_the_releases_is_no_release(box, tmp_path):
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    os.symlink(outside, os.path.join(box.prefix, "releases", "sneaky"))
    assert nu._release_named("sneaky", box.prefix) == ""
    assert nu._release_named("a", box.prefix) == box.a


# --- settled at the door's start (items 3, 4, 5) --------------------------------------------------------
def test_the_door_settles_what_a_restart_cut_short_before_it_serves(monkeypatch):
    from backend.services import native_update

    monkeypatch.setattr(native_update, "after_cut_off", lambda: True)
    monkeypatch.setattr(managed, "settle", lambda: True)
    monkeypatch.setattr(firewall, "settle_trial", lambda: False)
    from backend.services import nfs_engine

    monkeypatch.setattr(nfs_engine, "serve_safe_at_start", lambda: False)  # never this machine's exports
    assert host_door.settle_at_start() == ["update", "network trial"]

    def broken():
        raise RuntimeError("no systemd")

    monkeypatch.setattr(managed, "settle", broken)
    assert host_door.settle_at_start() == ["update"]  # one that fails keeps none of the others from it


# --- the firewall's turn-on is a trial (item 4) ----------------------------------------------------------
class Run:
    def __init__(self, timer="active", rc=0):
        self.calls, self.timer, self.rc = [], timer, rc

    def __call__(self, cmd, input=None, **kw):
        self.calls.append((cmd, input))
        out = self.timer if cmd[:2] == ["systemctl", "is-active"] else ""
        return SimpleNamespace(returncode=self.rc if cmd[0] == "systemd-run" else 0, stdout=out, stderr="")


@pytest.fixture
def fw(tmp_path, monkeypatch):
    monkeypatch.setattr(firewall, "STATE_FILE", str(tmp_path / "firewall.json"))
    monkeypatch.setattr(firewall, "TRIAL_FILE", str(tmp_path / "trial" / "firewall_trial.json"))
    monkeypatch.setattr(firewall, "_trial_file", lambda: firewall.TRIAL_FILE)
    monkeypatch.setattr(firewall, "IF_INET6", str(tmp_path / "none"))
    monkeypatch.setattr(firewall, "capability", lambda: (True, ""))
    monkeypatch.setattr(firewall, "_nft", lambda: "nft")
    monkeypatch.setitem(firewall._loaded, "text", "")
    return tmp_path


def test_turning_the_firewall_on_from_the_page_is_a_trial_kept_from_the_page(fw):
    run = Run()
    st = firewall.save(True, {"ssh": True}, run=run, trial=True)
    assert st["enabled"] is False  # kept as on only once kept
    arm = next(c for c, _ in run.calls if c[0] == "systemd-run")
    assert f"--on-active={firewall.TRIAL_SECS}" in arm and arm[-1] == "back"
    assert "policy drop" in run.calls[-1][1]  # the rules are loaded for the trial
    assert firewall.trial(run=run)["timeout_sec"] == firewall.TRIAL_SECS == managed.DEFAULT_TRIAL
    with pytest.raises(ValueError, match="still being tried"):
        firewall.try_on({"enabled": True}, run=run)
    kept = firewall.keep(run=run)
    assert kept["enabled"] is True and kept["outside"]["ssh"] is True
    assert ["systemctl", "stop", f"{firewall.TRIAL_UNIT}.timer"] in [c for c, _ in run.calls]
    assert firewall.trial(run=run) is None and firewall._loaded["text"]


def test_a_trial_nobody_keeps_turns_the_firewall_off_again(fw):
    run = Run()
    firewall.save(True, {}, run=run, trial=True)
    assert firewall.back(run=run)["enabled"] is False
    assert run.calls[-2][1] == "table inet kiboto\ndelete table inet kiboto\n"
    assert firewall.trial(run=run) is None
    assert firewall.back_from_trial(run=run) == {"back": False}
    assert firewall.keep(run=run)["enabled"] is False  # nothing to keep


def test_a_trial_whose_timer_a_restart_lost_goes_back_at_the_doors_start(fw):
    run = Run()
    firewall.save(True, {}, run=run, trial=True)
    assert firewall.settle_trial(Run(timer="active")) is False  # its timer still runs
    assert firewall.settle_trial(Run(timer="inactive")) is True
    assert firewall.trial(run=run) is None and firewall.settle_trial(run) is False


def test_no_way_back_means_no_trial(fw):
    run = Run(rc=1)
    with pytest.raises(RuntimeError, match="way back could not be set up"):
        firewall.save(True, {}, run=run, trial=True)
    assert firewall.trial(run=run) is None and not any(c[0][0] == "nft" for c in run.calls)


def test_rules_that_do_not_load_end_the_trial_at_once(fw):
    class Bad(Run):
        def __call__(self, cmd, input=None, **kw):
            r = super().__call__(cmd, input, **kw)
            return SimpleNamespace(returncode=1, stdout="", stderr="bad") if cmd[0] == "nft" else r

    run = Bad()
    with pytest.raises(RuntimeError, match="could not be loaded"):
        firewall.save(True, {}, run=run, trial=True)
    assert firewall.trial(run=run) is None


def test_without_systemd_this_process_keeps_the_time(fw):
    later = []

    def run(cmd, input=None, **kw):
        if cmd[0] in ("systemd-run", "systemctl"):
            raise FileNotFoundError(cmd[0])
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    firewall.try_on({"enabled": True}, run=run, later=lambda s, what: later.append(s))
    assert later == [firewall.TRIAL_SECS]
    assert firewall.settle_trial(run) is False  # no systemctl: the process's own timer holds


def test_the_door_offers_the_trial_and_cleans_what_is_sent(fw, monkeypatch):
    for op in ("firewall.try_on", "firewall.keep", "firewall.back", "firewall.trial"):
        assert op in host_door.OPERATIONS
    seen = []
    monkeypatch.setattr(firewall, "_load", lambda st, run=None: seen.append(st))
    monkeypatch.setattr(firewall, "_arm", lambda t, run, later: True)
    sent = {"enabled": True, "outside": {"ssh": True, "telnet": True}, "table": "flush ruleset"}
    reply = host_door.handle({"op": "firewall.try_on", "args": {"st": sent}}, 0)
    assert reply["ok"] is True and seen[0]["outside"]["ssh"] is True and "telnet" not in seen[0]["outside"]
    assert host_door.handle({"op": "firewall.trial", "args": {}}, 0)["result"]["timeout_sec"] == 60


def test_the_routes_keep_and_turn_off(fw, monkeypatch):
    from backend.api import firewall as api

    monkeypatch.setattr(firewall, "keep", lambda: {"enabled": True, "outside": {}})
    monkeypatch.setattr(firewall, "back", lambda: {"enabled": False, "outside": {}})
    monkeypatch.setattr(firewall, "trial", lambda: None)
    assert api.keep_firewall()["enabled"] is True and api.back_firewall()["trial"] is None

    def down():
        raise RuntimeError("the door is down")

    monkeypatch.setattr(firewall, "trial", down)
    assert api.get_firewall()["trial"] is None
    monkeypatch.setattr(firewall, "keep", down)
    with pytest.raises(Exception) as e:
        api.keep_firewall()
    assert getattr(e.value, "status_code", 0) == 502


def test_the_firewall_loads_before_the_network_at_boot(fw, monkeypatch):
    calls = []
    monkeypatch.setattr(firewall, "_load", lambda st, run=None: calls.append(st))
    assert firewall.load_at_boot() is False and calls == []  # off
    from backend.fsutil import atomic_write_json

    atomic_write_json(firewall.STATE_FILE, {"enabled": True, "outside": {"web": True}})
    assert firewall.load_at_boot() is True and calls[0]["outside"]["web"] is True
    assert firewall.main(["x", "load"]) == 0 and len(calls) == 2
    assert firewall.main(["x", "what"]) == 2
    monkeypatch.setattr(firewall, "back_from_trial", lambda **k: (_ for _ in ()).throw(RuntimeError("nft")))
    assert firewall.main(["x", "back"]) == 1
    with open(os.path.join(ROOT, "packaging", "kiboto-firewall.service")) as f:
        unit = f.read()
    assert "Before=network-pre.target" in unit and "DefaultDependencies=no" in unit
    assert "ExecStart=-/opt/kiboto/current/venv/bin/python -m backend.services.firewall load" in unit
    assert "kiboto-firewall.service" in nu.UNITS  # put in place on machines updated from before


def test_install_puts_the_early_firewall_in_place_and_uninstall_takes_it_away():
    with open(os.path.join(ROOT, "packaging", "install.sh")) as f:
        text = f.read()
    service = text.split("\nservice() {\n", 1)[1].split("\n}\n", 1)[0]
    assert 'install -m 644 "$src/packaging/kiboto-firewall.service"' in service
    assert "systemctl enable -q $early" in service and "early=kiboto-firewall.service" in service
    uninstall = text.split("\nuninstall() {\n", 1)[1].split("\n}\n", 1)[0]
    assert "/etc/systemd/system/kiboto-firewall.service" in uninstall
    assert "nfs-common" in nu.tools_of(ROOT)  # showmount and mount.nfs for NFS folders


def test_a_mesh_address_is_home_only_through_the_mesh_port(fw, monkeypatch):
    monkeypatch.setattr(firewall, "recorded", lambda: ())

    def route(dev):
        return lambda cmd, **k: SimpleNamespace(returncode=0, stdout=json.dumps([{"dev": dev}]))

    assert firewall._via_mesh("100.101.1.2", run=route("tailscale0")) is True
    assert firewall._via_mesh("100.101.1.2", run=route("wt0")) is True
    assert firewall._via_mesh("100.101.1.2", run=route("enp1s0")) is False
    assert firewall._via_mesh("100.101.1.2", run=lambda c, **k: SimpleNamespace(returncode=2, stdout="")) is False

    def gone(cmd, **k):
        raise FileNotFoundError("ip")

    assert firewall._via_mesh("100.101.1.2", run=gone) is False
    monkeypatch.setattr(firewall, "_via_mesh", lambda ip: False)
    assert firewall.is_home("100.101.1.2") is False  # on the wired port the rules do not let it in
    monkeypatch.setattr(firewall, "_via_mesh", lambda ip: True)
    assert firewall.is_home("100.101.1.2") is True


# --- network values read from the machine are checked (item 9) ------------------------------------------
def test_values_read_from_the_machine_are_checked_before_they_go_into_a_file(monkeypatch, tmp_path):
    monkeypatch.setattr(managed, "DIR", str(tmp_path))
    monkeypatch.setattr(managed, "mode_of", lambda port: "static")
    now = {"ip_address": "192.168.1.5", "cidr": 24, "gateway": "192.168.1.1", "dns1": "1.1.1.1", "dns2": "nonsense"}
    text = managed._address_settings_of("enp1s0", now)
    assert "Name=br0" in text and "Address=192.168.1.5/24" in text and "DNS=1.1.1.1" in text
    assert "nonsense" not in text  # a server that is not one is left out
    bad = {**now, "ip_address": "192.168.1.5/24\nPostUp=sh -c id"}
    with pytest.raises(ValueError):
        managed._address_settings_of("enp1s0", bad)
    with pytest.raises(ValueError):
        managed._port_settings("enp1s0", {**now, "gateway": "10.9.9.9\n[Network]"})
    assert "Address=192.168.1.5/24" in managed._port_settings("enp1s0", now)
    monkeypatch.setattr(managed, "mode_of", lambda port: "dhcp")
    assert "DHCP=yes" in managed._port_settings("enp1s0", {})


# --- the certificate and its key change together (item 8) ----------------------------------------------
def test_the_certificate_and_key_are_replaced_together_or_not_at_all(tmp_path, monkeypatch):
    from backend.services import acme_dns

    cert, key = tmp_path / "cert.pem", tmp_path / "key.pem"
    cert.write_bytes(b"old cert")
    key.write_bytes(b"old key")
    acme_dns.write_pair(str(cert), str(key), b"new cert", b"new key")
    assert cert.read_bytes() == b"new cert" and key.read_bytes() == b"new key"
    assert oct(key.stat().st_mode & 0o777) == "0o600"
    assert oct(cert.stat().st_mode & 0o777) == "0o600"  # only Kiboto reads its own HTTPS pair
    acme_dns.write_pair(str(cert), str(key), b"new cert", b"new key", key_mode=0o640)
    assert {oct(p.stat().st_mode & 0o777) for p in (cert, key)} == {"0o640"}  # a container's, through the group
    real = os.fdopen
    calls = []

    def second_fails(fd, *a, **k):
        calls.append(fd)
        if len(calls) == 2:
            os.close(fd)
            raise OSError(28, "No space left on device")
        return real(fd, *a, **k)

    monkeypatch.setattr(acme_dns.os, "fdopen", second_fails)
    with pytest.raises(OSError):
        acme_dns.write_pair(str(cert), str(key), b"newer cert", b"newer key")
    assert key.read_bytes() == b"new key" and cert.read_bytes() == b"new cert"  # the pair in use stays
    assert sorted(p.name for p in tmp_path.iterdir()) == ["cert.pem", "key.pem"]


# --- SSH passwords off after the first sign-in, until done (item 6) -------------------------------------
@pytest.fixture
def image_ssh(tmp_path, monkeypatch):
    from backend import runtime

    mark = tmp_path / "managed"
    mark.write_text("x")
    monkeypatch.setattr(runtime, "CONTAINER_MARKS", (str(tmp_path / "none"),))
    monkeypatch.setattr(runtime, "MANAGED_MARK", str(mark))
    monkeypatch.setattr(runtime, "SETTINGS", type("S", (), {"containerized": False})())
    d = tmp_path / "sshd_config.d"
    d.mkdir()
    (d / host_basics.IMAGE_SSH).write_text("PermitRootLogin yes\n")
    monkeypatch.setattr(host_basics, "SSHD_DIR", str(d))
    monkeypatch.setattr(host_basics, "_pending", lambda: str(tmp_path / "pending"))
    monkeypatch.setattr(door, "available", lambda sock=None: True)
    return tmp_path


def test_a_failed_first_try_is_tried_again_at_each_start(image_ssh, monkeypatch):
    def refused(op, **a):
        raise door.DoorError("the door refused it", "runtime")

    monkeypatch.setattr(door, "call", refused)
    host_basics._after_first_sign_in()  # the first sign-in: the door refused
    assert (image_ssh / "pending").exists() and host_basics.ssh_passwords() is True
    monkeypatch.setattr(
        door, "call", lambda op, **a: host_basics.set_ssh_passwords(False, lambda c, timeout=20: (0, ""))
    )
    assert host_basics.keys_only_when_pending() is True  # a later start
    assert host_basics.ssh_passwords() is False and not (image_ssh / "pending").exists()
    assert host_basics.keys_only_when_pending() is False  # done: never again


def test_an_error_of_the_door_is_caught_and_stays_pending(image_ssh, monkeypatch):
    (image_ssh / "pending").write_text("x")

    def broken(*a, **k):
        raise RuntimeError("the door did not finish answering")

    monkeypatch.setattr(host_basics, "keys_only_after_first_sign_in", broken)
    assert host_basics.keys_only_when_pending() is False and (image_ssh / "pending").exists()


def test_the_owners_own_choice_ends_the_retries(image_ssh, monkeypatch):
    (image_ssh / "pending").write_text("x")
    monkeypatch.setattr(door, "call", lambda op, **a: True)
    assert host_basics.choose_ssh_passwords(True) is True
    assert not (image_ssh / "pending").exists() and host_basics.keys_only_when_pending() is False


# --- the erase plan goes through the door; the replace plan of an encrypted pool (extra) ----------------
def test_the_erase_plan_is_read_by_the_door_and_says_tool_errors_plainly(monkeypatch, caplog):
    from backend.hardware.pal import pool_erase
    from backend.hardware.pal.generic_linux import GenericLinuxStorageAdapter

    assert host_door.OPERATIONS["storage.erase_plan"].args == {"pool_id": (str,)}
    a = GenericLinuxStorageAdapter.__new__(GenericLinuxStorageAdapter)
    monkeypatch.setattr(door, "available", lambda sock=None: True)
    asked = []
    monkeypatch.setattr(door, "call", lambda op, **k: asked.append((op, k)) or {"pool": "tank", "drives": []})
    assert a.erase_plan("tank")["pool"] == "tank" and asked == [("storage.erase_plan", {"pool_id": "tank"})]
    monkeypatch.setattr(door, "available", lambda sock=None: False)
    btrfs = SimpleNamespace(id="tank", name="tank", fs_type="btrfs", pool_type="single", mountpoint="/mnt/tank")
    monkeypatch.setattr(a, "resolve_pool", lambda pid: btrfs, raising=False)
    monkeypatch.setattr(a, "_run_cmd", lambda cmd, **k: (1, "", "ERROR: cannot open /dev/vdd: Permission denied"))
    with pytest.raises(RuntimeError) as e:
        a.erase_plan("tank")
    assert "Permission denied" not in str(e.value) and "Btrfs did not give the id of tank" in str(e.value)
    assert "Permission denied" in caplog.text
    refused = pool_erase.EraseRefused("plain", "x" * 900)
    assert len(refused.detail) == 400


def test_the_door_checks_the_erase_plans_pool_name(monkeypatch):
    from backend.hardware import pal_storage

    seen = []
    monkeypatch.setattr(
        pal_storage,
        "get_storage_platform",
        lambda: SimpleNamespace(erase_plan=lambda pool_id: seen.append(pool_id) or {}),
    )
    assert host_door.handle({"op": "storage.erase_plan", "args": {"pool_id": "tank"}}, 0)["ok"] is True
    assert host_door.handle({"op": "storage.erase_plan", "args": {"pool_id": "../etc"}}, 0)["ok"] is False
    assert seen == ["tank"]


def test_an_encrypted_pool_offers_no_replacement_while_every_drive_is_there():
    from backend.hardware.pal import drive_replace

    plan = {"luks": True, "can": True, "why": "", "members": [{"state": "ONLINE"}, {"state": "ONLINE"}]}
    shown = drive_replace.for_the_page(plan)
    assert shown["can"] is False and shown["why"] == "luks_working" and shown["message"] == drive_replace.LUKS_WORKING
    gone = {**plan, "members": [{"state": "ONLINE"}, {"state": "MISSING"}]}
    assert drive_replace.for_the_page(gone)["can"] is True
    assert drive_replace.for_the_page({**plan, "luks": False})["can"] is True


def test_a_locked_encrypted_pool_at_boot_is_no_error_and_is_said_after_the_unlock(monkeypatch, capsys, caplog):
    from backend.hardware.pal import pool_encryption, pool_registry
    from backend.services import pools_at_boot

    rows = [{"name": "vault", "luks": ["u"]}, {"name": "safe", "luks": ["v"]}]
    monkeypatch.setattr(pool_registry, "load", lambda: rows)
    monkeypatch.setattr(pool_registry, "bring_back", lambda row, run, force=False: pool_registry.LUKS_LOCKED)
    import logging

    with caplog.at_level(logging.INFO):
        done = pool_registry.bring_back_all(lambda cmd: (0, "", ""))
    assert done == {"vault": pool_registry.LUKS_LOCKED, "safe": pool_registry.LUKS_LOCKED}
    assert not [r for r in caplog.records if r.levelno >= logging.ERROR]
    monkeypatch.setattr(pool_registry, "bring_back_all", lambda run: done)
    monkeypatch.setattr(
        pool_encryption, "unlock_all_at_boot", lambda: {"vault": "", "safe": pool_encryption.AUTO_UNLOCK_OFF}
    )
    from backend.services import web_user

    monkeypatch.setattr(web_user, "let_into_pools", lambda: None)
    monkeypatch.setattr(web_user, "ensure_sandbox_users", lambda pools_up=True: "ok")
    monkeypatch.setattr(pools_at_boot, "adopt_zfs_marks", lambda: 0)
    assert pools_at_boot.main() == 0
    out = capsys.readouterr().out
    assert "vault: there (opened with its key)" in out and "safe: locked (encrypted): waits for its key" in out
    assert "NOT there" not in out


def test_stop_failure_preserves_recovery_and_blocks_another_switch(box):
    nu.point_at(box.b, box.prefix)
    _cut_off(box, {"restore": "/snap/s", "undoing": True})
    assert nu.finish(box.prefix, lambda cmd, **k: (1, "timeout")) == "recovery_pending"
    assert not box.steps and not box.results and nu._marked(box.prefix)["undoing"]
    with pytest.raises(nu.UpdateBusy):
        nu.apply(box.a, box.data, 8082, "next", box.prefix, box.run)
    assert nu.finish(box.prefix, box.run) == "rolled_back"
    assert box.steps.count("restore s") == 1 and nu._marked(box.prefix) is None


def test_no_snapshot_if_initial_stop_failed(box):
    assert nu.apply(box.b, box.data, 8082, "img", box.prefix, lambda cmd, **kw: (1, "timeout")) == "recovery_pending"
    assert not box.steps and not box.results and nu._marked(box.prefix)
    assert nu.finish(box.prefix, box.run) == "not_applied"


def test_interrupted_return_to_older_build_uses_original_helper(box):
    nu.point_at(box.b, box.prefix)
    _cut_off(box, {"kind": "back", "restore": "/snap/s", "undoing": True, "data_changed": True})
    ran = []
    assert nu.after_cut_off(box.prefix, lambda cmd, **kw: ran.append(cmd) or (0, ""))
    assert f"--working-directory={box.a}" in ran[0]
