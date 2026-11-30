"""E5: a daily pass empties the Recycle Bins that only SMB fills, never on a sleeping disk."""

import pytest

from backend.services import recycle_bin as rb
from backend.services import scheduler


def test_awake_bins_are_emptied_and_sleeping_ones_not_read(monkeypatch, tmp_path):
    awake, sleeping = tmp_path / "media", tmp_path / "photos"
    for share in (awake, sleeping):
        (share / rb.BIN / "files").mkdir(parents=True)
    read, emptied = [], []
    monkeypatch.setattr(rb, "_index", lambda: {"bins": {}})
    monkeypatch.setattr(rb, "asleep", lambda d: "photos" in d)
    monkeypatch.setattr(rb, "plain_bin", lambda d: read.append(d) or True)
    monkeypatch.setattr(rb, "auto_empty", lambda d: emptied.append(d) or 2)
    assert rb.sweep([str(awake), str(sleeping), ""]) == 2
    assert emptied == [str(awake / rb.BIN)]
    assert all("photos" not in d for d in read)  # nothing on the sleeping disk was read


def test_the_scheduler_sweeps_once_a_day(monkeypatch):
    started = []

    class T:
        def __init__(self, target, daemon, name):
            started.append(name)

        def start(self):
            pass

    monkeypatch.setattr(scheduler.threading, "Thread", T)
    monkeypatch.setitem(scheduler._BIN_SWEEP, "at", 0.0)
    monkeypatch.setitem(scheduler._BIN_SWEEP, "running", False)
    scheduler._maybe_sweep_bins(100_000.0)
    scheduler._BIN_SWEEP["running"] = False
    scheduler._maybe_sweep_bins(100_000.0 + 3600)  # an hour later: not again
    assert started == ["recycle-bin-sweep"]


def test_the_daily_pass_runs_in_its_thread_and_is_free_again_after(monkeypatch):
    """The thread's body: the shares' folders go to sweep(); a failure is logged and the next day's
    pass may run again."""
    from types import SimpleNamespace

    from backend.hardware import pal_storage

    swept = []

    class T:
        def __init__(self, target, daemon, name):
            self.target = target

        def start(self):
            self.target()

    shares = [SimpleNamespace(mountpoint="/mnt/user/media"), SimpleNamespace(mountpoint="")]
    monkeypatch.setattr(scheduler.threading, "Thread", T)
    monkeypatch.setattr(pal_storage, "get_storage_platform", lambda: SimpleNamespace(list_shares=lambda: shares))
    monkeypatch.setattr(rb, "sweep", lambda folders: swept.append(folders) or 1)
    monkeypatch.setitem(scheduler._BIN_SWEEP, "at", 0.0)
    monkeypatch.setitem(scheduler._BIN_SWEEP, "running", False)
    scheduler._maybe_sweep_bins(100_000.0)
    assert swept == [["/mnt/user/media"]] and scheduler._BIN_SWEEP["running"] is False

    def broken(folders):
        raise OSError("disk gone")

    monkeypatch.setattr(rb, "sweep", broken)
    scheduler._maybe_sweep_bins(100_000.0 + scheduler.BIN_SWEEP_EVERY_SECS)
    assert scheduler._BIN_SWEEP["running"] is False  # a failed pass does not block the next one


def test_a_bin_that_cannot_be_read_is_skipped(monkeypatch, tmp_path):
    good, bad = tmp_path / "a" / rb.BIN, tmp_path / "b" / rb.BIN
    good.mkdir(parents=True)
    bad.mkdir(parents=True)
    monkeypatch.setattr(rb, "_index", lambda: {"bins": {str(good): {}, str(bad): {}}})
    monkeypatch.setattr(rb, "asleep", lambda d: False)
    monkeypatch.setattr(rb, "plain_bin", lambda d: True)

    def empty(d):
        if d == str(bad):
            raise OSError("permission denied")
        return 3

    monkeypatch.setattr(rb, "auto_empty", empty)
    assert rb.sweep([]) == 3


def test_the_watchers_include_the_daily_pass(monkeypatch):
    calls = []
    monkeypatch.setattr(scheduler, "_maybe_run_weakness_feed", lambda now: calls.append("feed"))
    monkeypatch.setattr(scheduler, "_maybe_watch_data_space", lambda now: calls.append("space"))
    monkeypatch.setattr(scheduler, "_watch_apps", lambda: calls.append("apps"))
    monkeypatch.setattr(scheduler, "_maybe_sweep_bins", lambda now: calls.append(("bins", now)))
    scheduler._run_watchers(5.0)
    assert calls == ["feed", "space", "apps", ("bins", 5.0)]
