"""Tiering fixes from the full storage review (OS9-STORAGE-2, -13, -18, -19, -21): a night with
thousands of files goes through the host door in requests it accepts, a killed mover's half copy is
hidden and cleared, a file written to while it was checked stays, a too-big file is skipped, and
the nightly runs leave sleeping drives alone."""

import json
import os
import threading
import time
from types import SimpleNamespace

import pytest

from backend import door
from backend.services import host_door, offsite_backup, sleep_wait, tier_merge, tier_mover, tiering

DAY = 86400


@pytest.fixture(autouse=True)
def quiet(monkeypatch):
    monkeypatch.setattr(sleep_wait, "path_asleep", lambda path: False)
    monkeypatch.setattr(sleep_wait, "_WAITING", set())
    monkeypatch.setattr(tier_mover, "acls_like", lambda *a, **k: None)  # no ACLs on every test machine


@pytest.fixture
def sides(tmp_path):
    fast, slow = tmp_path / "fast", tmp_path / "slow"
    fast.mkdir()
    slow.mkdir()
    return fast, slow


# --- OS9-STORAGE-2: thousands of files through the host door --------------------------------------
def test_twenty_thousand_names_go_through_the_door_in_requests_it_accepts(monkeypatch, tmp_path):
    files = [f"Photos/2019/{n:05d}-holiday-at-the-lake-{'é' * 20}.jpg" for n in range(tiering.MAX_FILES_PER_RUN)]
    folder = {"name": "Photos", "fast": "/s/fast/.kiboto-tier/Photos", "id": "p1"}
    slow = ("/s/slow/.kiboto-tier/Photos", 64)
    seen = []

    def moved_here(fast, slow, keep_free, files):
        seen.append(len(files))
        return {"moved": files, "bytes": len(files), "counts": {"moved": len(files)}, "errors": [], "stopped": ""}

    def via(op, here, **args):
        wire = json.dumps({"op": op, "args": args}).encode() + b"\n"  # as door.call sends it
        assert len(wire) <= host_door.MAX_REQUEST
        answer = host_door.handle(json.loads(wire), 1000)
        assert answer["ok"], answer
        return answer["result"]

    monkeypatch.setattr(tiering, "move_here", moved_here)
    monkeypatch.setattr(host_door, "_audit", lambda *a: None)
    monkeypatch.setattr(door, "via", via)
    monkeypatch.setattr(tiering.runtime, "without_root", lambda: True)
    assert tiering._hand_to_mover(folder, str(tmp_path / "job"), files, slow) == ""
    done = json.loads((tmp_path / "job" / "result.json").read_text())
    assert len(seen) > 1 and sum(seen) == len(files) and done["moved"] == files
    assert done["bytes"] == len(files) and done["counts"] == {"moved": len(files)}


def test_a_group_that_stops_ends_the_run_and_what_moved_before_still_counts(monkeypatch):
    folder = {"name": "Films", "fast": "/f", "id": "f1"}
    answers = [
        {"moved": ["a"], "bytes": 5, "counts": {"moved": 1}, "errors": [{"file": "x", "why": "EIO"}]},
        {"moved": ["b"], "bytes": 7, "counts": {"moved": 1, "no_room": 1}, "stopped": "full"},
        {"moved": ["never"]},
    ]
    monkeypatch.setattr(tiering, "batches", lambda files, room: [["a", "x"], ["b", "c"], ["d"]])
    monkeypatch.setattr(door, "via", lambda op, here, **kw: answers.pop(0))
    done = tiering._through_door(folder, ["a", "x", "b", "c", "d"], ("/s", 64))
    assert done["moved"] == ["a", "b"] and done["bytes"] == 12 and done["stopped"] == "full"
    assert (
        done["counts"] == {"moved": 2, "no_room": 1} and len(done["errors"]) == 1 and answers == [{"moved": ["never"]}]
    )

    calls = []

    def fails_second(op, here, **kw):
        calls.append(kw["files"])
        if len(calls) > 1:
            raise RuntimeError("door lost")
        return {"moved": kw["files"]}

    monkeypatch.setattr(door, "via", fails_second)
    done = tiering._through_door(folder, ["a", "b", "c"], ("/s", 64))
    assert done["moved"] == ["a", "x"] and done["why"] == "no_start"
    monkeypatch.setattr(door, "via", lambda op, here, **kw: "odd")
    assert tiering._through_door(folder, ["a"], ("/s", 64))["why"] == "no_result"
    clock = iter([0.0, tiering.RUN_LIMIT_SECS + 1.0])
    monkeypatch.setattr(tiering.time, "time", lambda: next(clock))
    assert tiering._through_door(folder, ["a"], ("/s", 64))["why"] == "too_long"


def test_groups_stay_under_the_room_and_a_long_name_gets_its_own():
    assert tiering.batches([], 100) == []
    groups = tiering.batches(["a" * 30] * 10 + ["b" * 500], 100)
    assert sum(len(g) for g in groups) == 11 and groups[-1] == ["b" * 500]
    assert all(sum(len(json.dumps(n)) + 2 for n in g) <= 100 for g in groups[:-1])


# --- OS9-STORAGE-13: a killed or timed-out mover ------------------------------------------------
def test_a_mover_that_runs_too_long_is_asked_to_stop_then_killed(monkeypatch, tmp_path):
    monkeypatch.setattr(tiering, "MOVE_DIR", str(tmp_path / "move"))
    monkeypatch.setattr(tier_merge, "door_merges", lambda: [{"fast": "/f", "slow": "/s"}])
    did = []

    class Mover:
        def __init__(self, cmd, **kw):
            assert kw["pass_fds"] and kw["stdout"] is not None
            (tmp_path / "move" / "result.json").write_text(json.dumps({"moved": ["a"], "stopped": "asked"}))

        def wait(self, timeout=None):
            did.append(("wait", timeout))
            if "kill" not in did:
                import subprocess

                raise subprocess.TimeoutExpired("mover", timeout)
            return -9

        def terminate(self):
            did.append("term")

        def kill(self):
            did.append("kill")

    monkeypatch.setattr("subprocess.Popen", Mover)
    done = tiering.move_here("/f", "/s", 64, ["a"])
    assert done == {"moved": ["a"], "stopped": "asked", "why": "too_long"}
    assert did == [("wait", tiering.RUN_LIMIT_SECS), "term", ("wait", tiering.STOP_WAIT_SECS), "kill", ("wait", None)]


def test_a_mover_still_at_work_is_not_doubled(monkeypatch, tmp_path):
    monkeypatch.setattr(tiering, "MOVE_DIR", str(tmp_path / "move"))
    monkeypatch.setattr(tier_merge, "door_merges", lambda: [{"fast": "/f", "slow": "/s"}])
    os.makedirs(tmp_path / "move")
    held = tiering._move_lock()
    assert held is not None
    try:
        monkeypatch.setattr("subprocess.Popen", lambda *a, **k: pytest.fail("a second mover started"))
        assert tiering.move_here("/f", "/s", 64, ["a"]) == {"why": "busy"}
    finally:
        os.close(held)
    again = tiering._move_lock()
    assert again is not None
    os.close(again)


def test_the_copy_in_progress_is_hidden_and_a_long_name_still_fits():
    assert tier_mover.part_name("movie.mkv") == ".movie.mkv" + tier_mover.PART
    long = "x" * 250
    short = tier_mover.part_name(long)
    assert short.startswith(".") and short.endswith(tier_mover.PART) and len(short) < tier_mover.NAME_MAX


def test_a_half_copy_left_by_a_killed_mover_is_cleared_and_the_file_moves(sides):
    fast, slow = sides
    (fast / "movie.mkv").write_text("the whole film")
    (slow / tier_mover.part_name("movie.mkv")).write_text("half")
    (slow / ("movie.mkv" + tier_mover.PART)).write_text("half, from before")  # the old suffix name
    os.mkdir(slow / ("other.mkv" + tier_mover.PART))  # not a file: left alone
    assert tier_mover.move_one(str(fast), str(slow), "movie.mkv") == ("moved", 14)
    assert sorted(os.listdir(slow)) == ["movie.mkv", "other.mkv" + tier_mover.PART]
    assert (slow / "movie.mkv").read_text() == "the whole film" and not (fast / "movie.mkv").exists()


# --- OS9-STORAGE-18: a write made while the copy is checked ----------------------------------------
def test_a_file_written_to_while_it_was_checked_stays_and_the_copy_goes(sides, monkeypatch):
    fast, slow = sides
    src = fast / "doc.txt"
    src.write_text("version one")
    real = tier_mover._hash_at

    def hash_then_someone_writes(dir_fd, name, from_drive=False):
        digest = real(dir_fd, name, from_drive)
        if from_drive:  # the copy has been read back: now the original changes in place
            st = os.stat(src)
            with open(src, "r+") as f:
                f.write("VERSION ONE")
            os.utime(src, ns=(st.st_atime_ns, st.st_mtime_ns))  # same size and time: only ctime tells
        return digest

    monkeypatch.setattr(tier_mover, "_hash_at", hash_then_someone_writes)
    assert tier_mover.move_one(str(fast), str(slow), "doc.txt") == ("changed", 0)
    assert src.read_text() == "VERSION ONE" and os.listdir(slow) == []


def test_a_file_opened_while_it_was_checked_stays(sides, monkeypatch):
    fast, slow = sides
    (fast / "doc.txt").write_text("text")
    asked = []

    def in_use(path, dir_fd=None):
        asked.append(dir_fd is not None)
        return dir_fd is not None  # free at the start, open by someone at the end

    monkeypatch.setattr(tier_mover, "in_use", in_use)
    assert tier_mover.move_one(str(fast), str(slow), "doc.txt") == ("changed", 0)
    assert asked == [False, True] and (fast / "doc.txt").exists() and os.listdir(slow) == []


# --- OS9-STORAGE-21: one file bigger than the free space ------------------------------------------
def test_a_file_too_big_for_the_slow_side_is_skipped_and_the_rest_still_move(sides, monkeypatch):
    fast, slow = sides
    (fast / "a.txt").write_text("small")
    frsize = os.statvfs(str(slow)).f_frsize
    (fast / "huge.bin").write_bytes(b"\0" * 8 * frsize)
    (fast / "c.txt").write_text("small")

    class Drive:
        f_frsize = frsize
        f_bavail = tier_mover.ROOM_KEPT // frsize + 2  # the room kept plus two blocks: small files fit

    monkeypatch.setattr(tier_mover.os, "statvfs", lambda path: Drive)
    out = tier_mover.run({"fast": str(fast), "slow": str(slow), "files": ["a.txt", "huge.bin", "c.txt"]})
    assert out["moved"] == ["a.txt", "c.txt"] and out["stopped"] == "" and out["counts"]["too_big"] == 1
    assert (fast / "huge.bin").exists()


# --- OS9-STORAGE-19: sleeping drives ---------------------------------------------------------------
def test_the_night_run_waits_while_the_fast_side_sleeps(monkeypatch):
    folder = {"id": "f1", "name": "Films", "fast": "/pool/films", "since": 1.0, "last_run": None}
    monkeypatch.setattr(tiering, "folders", lambda: [folder])
    monkeypatch.setattr(tiering, "_left_merged", lambda: [])
    monkeypatch.setattr(tiering, "_ran", {})
    monkeypatch.setattr(tiering.open_watch, "status", lambda: {"watching": True, "folders": [], "error": ""})
    started = []
    monkeypatch.setattr(tiering, "_run_all", lambda names, now: started.append(names))
    asleep = {"/pool/films"}
    monkeypatch.setattr(sleep_wait, "path_asleep", lambda path: path in asleep)
    at = time.mktime((2026, 12, 5, 3, 0, 5, 0, 0, -1))
    folder["last_run"] = {"ended": at - DAY}
    assert tiering.run_due(at) == [] and sleep_wait.waiting("tiering:f1")
    assert tiering.run_due(at + 60) == []  # still asleep
    asleep.clear()
    assert tiering.run_due(at + 3600) == ["Films"] and not sleep_wait.waiting("tiering:f1")
    for t in threading.enumerate():
        if t.name == "tiering-night":
            t.join(5)
    assert started == [["Films"]] and tiering.run_due(at + 3660) == []
    asleep.add("/pool/films")
    folder["last_run"] = {"ended": at - 4 * DAY}  # no run for days: it goes ahead
    assert tiering.run_due(at + DAY) == ["Films"]


def test_a_left_merged_folder_with_a_sleeping_slow_side_is_not_looked_at(monkeypatch):
    merges = {"/m/a": {"slow": "/slow/a"}, "/m/b": {"slow": "/slow/b"}}
    monkeypatch.setattr(tier_merge, "of", lambda path: merges.get(path))
    monkeypatch.setattr(sleep_wait, "path_asleep", lambda path: path == "/slow/a")
    tried = []
    monkeypatch.setattr(tier_merge, "remove_if_empty", lambda path: tried.append(path) or False)
    tiering._unmerge(["/m/a", "/m/b"])
    assert tried == ["/m/b"]


def test_a_quiet_night_because_the_drives_slept_is_not_a_warning(monkeypatch):
    events = []
    monkeypatch.setattr("backend.state.add_event", lambda *a, **k: events.append(a))
    tiering._tell({"name": "Films"}, {"why": "asleep", "errors": [], "moved": 0})
    assert events == []


def test_the_off_site_check_and_drill_wait_while_their_drives_sleep(monkeypatch):
    at = time.mktime((2026, 12, 5, 5, 0, 0, 0, 0, -1))
    repo = {"id": "r1", "hour": 2, "initialized": True, "location": "/mnt/usb/backup", "paths": ["/mnt/pool/photos"]}
    repo.update(last_backup=at - 3600, last_check=at - 8 * DAY, last_drill=at - 31 * DAY, created_at=at - 9 * DAY)
    monkeypatch.setattr(offsite_backup, "list_repos", lambda: [repo])
    monkeypatch.setattr(offsite_backup, "_due_and_awake", lambda r, now: False)
    started = []
    fake = SimpleNamespace(
        Thread=lambda target, args, **k: SimpleNamespace(start=lambda: started.append(args[0].__name__))
    )
    monkeypatch.setattr(offsite_backup, "threading", fake)  # this module's name only, not every thread
    asleep = {"/mnt/usb/backup"}
    monkeypatch.setattr(sleep_wait, "path_asleep", lambda path: path in asleep)
    offsite_backup.run_due(at)  # 05:00: the check's hour, its repository's drive sleeps
    assert started == [] and sleep_wait.waiting("offsite-check:r1")
    asleep.clear()
    offsite_backup.run_due(at + 1800)
    assert started == ["check"] and not sleep_wait.waiting("offsite-check:r1")
    repo["last_check"] = at + 1800
    asleep.add("/mnt/pool/photos")  # the drill reads a live file of the backed-up folder
    offsite_backup.run_due(at + 3600)  # 06:00: the drill's hour
    assert started == ["check"] and sleep_wait.waiting("offsite-drill:r1")
    asleep.clear()
    offsite_backup.run_due(at + 4 * 3600)  # awake later: the owed drill runs
    assert started == ["check", "drill"]
