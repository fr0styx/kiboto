"""music-5: the music library follows the Music folders as they change.

Real songs (tiny tagged MP3s written with PyAV) in a folder shared as "Music". Covered: the walk stats
known folders and lists only changed ones (a song added, a folder removed or renamed with its stars
kept, a new folder scanned whole), it misses a song tagged again in place and the full scan catches
it; sleeping drives are neither walked nor scanned; a library from before music-5 is scanned whole
once. The change watch with a fake inotify (any machine): every known folder watched, changes marked
per folder and scanned after the quiet time (or the longest wait), new folders watched and one that
changed before its watch marked again, the kernel's queue overflowing or too many marked folders
make it walk, a running full scan makes it wait; it falls back to the walk with the reason kept when
the kernel has no watches left, when there are more folders than it may watch, when inotify is not
there, and for a Music folder on a network drive. The scheduler's round: full scan at night, or when
none ran for days, else the walk (less often while everything is watched). The real inotify, on Linux
only (CI): a song copied into a watched folder is in the library after one round of the reader."""

from __future__ import annotations

import errno
import itertools
import os
import sys
import threading
import time

import pytest

from backend.services import live_folders, music_phones, music_watch
from backend.services import music_library as ml
from tests.test_mus2_library_model import lib, write_song  # noqa: F401


class FakeInotify:
    """inotify's shape, in memory: tests say which folder changed."""

    def __init__(self, room: int | None = None) -> None:
        self.room = room  # watches the "kernel" has left
        self.paths: dict[int, str] = {}
        self.events: list[tuple[int, int]] = []
        self.last_errno = 0
        self.closed = False
        self._next = 1

    def add(self, path):
        if self.room is not None and len(self.paths) >= self.room:
            self.last_errno = errno.ENOSPC
            return None
        if not os.path.isdir(path):
            self.last_errno = errno.ENOENT
            return None
        wd = next((w for w, p in self.paths.items() if p == path), self._next)
        self._next += wd == self._next
        self.paths[wd] = path
        return wd

    def remove(self, wd):
        self.paths.pop(wd, None)

    def read(self, timeout):
        out, self.events = self.events, []
        return out

    def close(self):
        self.closed = True

    def change(self, path, mask=live_folders.IN_CREATE):
        wd = next(w for w, p in self.paths.items() if p == path)
        self.events.append((wd, mask))


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def _watch(fake=None, **kw):
    fake = fake or FakeInotify()
    clock = Clock()
    w = music_watch.MusicWatch(backend_factory=lambda: fake, clock=clock, threaded=False, **kw)
    return w, fake, clock


def _settle(w, clock):
    """The reader takes what changed, then the quiet time passes and it reads again."""
    w.pump()
    clock.now += music_watch.DEBOUNCE_S
    w.pump()


def _song(root, rel, title, album="Tides", artist="Ana Moss", track="1"):
    write_song(root / rel, title=title, artist=artist, album=album, track=track)


def _titles():
    return sorted(s["title"] for s in ml.all_songs())


def _roots():
    return ml.music_roots()


# --- the walk -------------------------------------------------------------------------------------


def test_the_walk_lists_only_changed_folders_and_keeps_ids_of_a_renamed_folder(lib):  # noqa: F811
    _song(lib.root, "Ana Moss/Tides/01.mp3", "Low tide")
    _song(lib.root, "Den Trio/Night Bus/01.mp3", "Last stop", album="Night Bus", artist="Den Trio")
    ml.scan(now=1000.0)
    kept = ml.kept_folders()[str(lib.root)]
    assert str(lib.root / "Ana Moss" / "Tides") in kept and str(lib.root) in kept
    low = next(s for s in ml.all_songs() if s["title"] == "Low tide")
    ml.set_stars("u1", [low["id"]], True, now=1.0)
    # nothing changed: every folder is looked at, none listed again
    out = ml.walk(now=2000.0)
    assert out["looked"] == 0 and out["changed"] is False and ml.summary()["walked_at"] == 2000.0
    # a song added in an album folder: that folder alone is listed
    _song(lib.root, "Ana Moss/Tides/02.mp3", "High tide", track="2")
    out = ml.walk(now=3000.0)
    assert out["looked"] == 1 and out["changed"] is True
    assert _titles() == ["High tide", "Last stop", "Low tide"]
    # the album folder renamed: its songs keep their ids (and stars); the new folder is known
    os.rename(lib.root / "Ana Moss" / "Tides", lib.root / "Ana Moss" / "Tides (2019)")
    ml.walk(now=4000.0)
    moved = next(s for s in ml.all_songs() if s["title"] == "Low tide")
    assert moved["id"] == low["id"] and "Tides (2019)" in moved["path"] and ml.stars("u1") == {low["id"]: 1.0}
    kept = ml.kept_folders()[str(lib.root)]
    assert str(lib.root / "Ana Moss" / "Tides (2019)") in kept and str(lib.root / "Ana Moss" / "Tides") not in kept
    # an artist's folder removed: its songs and folders go
    for name in os.listdir(lib.root / "Den Trio" / "Night Bus"):
        os.remove(lib.root / "Den Trio" / "Night Bus" / name)
    os.rmdir(lib.root / "Den Trio" / "Night Bus")
    os.rmdir(lib.root / "Den Trio")
    ml.walk(now=5000.0)
    assert _titles() == ["High tide", "Low tide"]
    assert not any("Den Trio" in p for p in ml.kept_folders()[str(lib.root)])


def test_the_walk_misses_a_retag_in_place_and_the_full_scan_catches_it(lib):  # noqa: F811
    _song(lib.root, "Ana Moss/Tides/01.mp3", "Low tide")
    ml.scan(now=1000.0)
    folder = lib.root / "Ana Moss" / "Tides"
    before = os.stat(folder).st_mtime_ns
    _song(lib.root, "Ana Moss/Tides/01.mp3", "Low tide (live)")  # written over itself: the folder is the same
    os.utime(folder, ns=(before, before))
    assert ml.walk(now=2000.0)["looked"] == 0 and _titles() == ["Low tide"]
    ml.scan(now=3000.0)
    assert _titles() == ["Low tide (live)"]


def test_a_new_folder_is_scanned_whole_and_a_disc_folder_gets_its_albums_picture(lib):  # noqa: F811
    _song(lib.root, "Ana Moss/Tides/01.mp3", "Low tide")
    ml.scan(now=1000.0)
    album = lib.root / "Ana Moss" / "Waves"
    _song(lib.root, "Ana Moss/Waves/CD1/01.mp3", "One", album="Waves")
    _song(lib.root, "Ana Moss/Waves/CD2/01.mp3", "Two", album="Waves")
    (album / "cover.jpg").write_bytes(b"\xff\xd8 picture")
    (lib.root / "Ana Moss" / ".hidden").mkdir()
    out = ml.scan_folders([str(lib.root / "Ana Moss")], now=2000.0)
    assert out["changed"] is True and str(album / "CD2") in out["dirs"] and str(album) in out["dirs"]
    two = next(s for s in ml.all_songs() if s["title"] == "Two")
    assert two["cover"] == "../cover.jpg" and two["disc"] == 2
    assert not any(".hidden" in p for p in ml.kept_folders()[str(lib.root)])
    # a song added to the CD2 folder alone: the picture still comes from the album's folder
    _song(lib.root, "Ana Moss/Waves/CD2/02.mp3", "Three", album="Waves", track="2")
    ml.scan_folders([str(album / "CD2")], now=3000.0)
    assert next(s for s in ml.all_songs() if s["title"] == "Three")["cover"] == "../cover.jpg"
    # a folder outside the Music folders, or one that is now a file, changes nothing it should not
    assert ml.scan_folders(["/elsewhere"], now=4000.0)["changed"] is False
    for name in os.listdir(album / "CD1"):
        os.remove(album / "CD1" / name)
    os.rmdir(album / "CD1")
    (album / "CD1").write_text("not a folder")
    ml.scan_folders([str(album / "CD1")], now=5000.0)
    assert "One" not in _titles() and str(album / "CD1") not in ml.kept_folders()[str(lib.root)]


def test_sleeping_drives_are_not_walked_and_one_scan_runs_at_a_time(lib, monkeypatch):  # noqa: F811
    from backend.services import sleep_wait

    _song(lib.root, "Ana Moss/Tides/01.mp3", "Low tide")
    ml.scan(now=1000.0)
    _song(lib.root, "Ana Moss/Tides/02.mp3", "High tide", track="2")
    monkeypatch.setattr(sleep_wait, "path_asleep", lambda path: True)
    looked = []
    monkeypatch.setattr(ml, "_changed_below", lambda root, kept: looked.append(root) or [])
    out = ml.walk(now=2000.0)
    assert out["asleep"] == ["Music"] and out["looked"] == 0 and looked == []  # not one stat
    assert ml.scan_folders([str(lib.root / "Ana Moss" / "Tides")], now=2100.0)["asleep"] == ["Music"]
    assert _titles() == ["Low tide"]
    monkeypatch.setattr(sleep_wait, "path_asleep", lambda path: False)
    assert ml._SCAN.acquire(blocking=False)
    try:
        assert ml.walk()["busy"] is True and ml.scan_folders(["/x"])["busy"] is True
    finally:
        ml._SCAN.release()


def test_a_library_from_before_the_walk_is_scanned_whole_once(lib):  # noqa: F811
    _song(lib.root, "Ana Moss/Tides/01.mp3", "Low tide")
    ml.scan(now=1000.0)
    with ml.db(write=True) as conn:  # as music-4 left it: no folders kept
        conn.execute("DELETE FROM dirs")
    _song(lib.root, "Ana Moss/Tides/02.mp3", "High tide", track="2")
    out = ml.walk(now=2000.0)
    assert out["looked"] == 1 and _titles() == ["High tide", "Low tide"]
    assert str(lib.root / "Ana Moss" / "Tides") in ml.kept_folders()[str(lib.root)]
    # a Music folder no longer shared: what was kept of its folders goes with the full scan
    from backend.services import share_access

    lib.shares.clear()
    assert share_access.known_shares() == []
    ml.scan(now=3000.0)
    assert ml.kept_folders() == {} and ml.all_songs() == []


# --- the change watch -----------------------------------------------------------------------------


def test_the_watch_marks_folders_and_scans_them_after_the_quiet_time(lib, monkeypatch):  # noqa: F811
    monkeypatch.setattr(music_watch, "network_folder", lambda path: False)
    _song(lib.root, "Ana Moss/Tides/01.mp3", "Low tide")
    ml.scan(now=1000.0)
    w, fake, clock = _watch(asleep=lambda p: False)
    state = w.start(_roots(), ml.kept_folders())
    assert state["state"] == "watching" and state["folders"] == 3 and w.everywhere()
    tides = str(lib.root / "Ana Moss" / "Tides")
    _song(lib.root, "Ana Moss/Tides/02.mp3", "High tide", track="2")
    fake.change(tides)
    w.pump()
    assert w.status()["pending"] == 1 and _titles() == ["Low tide"]  # still quiet time
    clock.now += music_watch.DEBOUNCE_S
    w.pump()
    assert _titles() == ["High tide", "Low tide"] and w.status()["changed_at"] is not None
    # a new album: its folder is scanned whole and then watched itself
    _song(lib.root, "Ana Moss/Waves/01.mp3", "Wave", album="Waves")
    fake.change(str(lib.root / "Ana Moss"))
    _settle(w, clock)
    assert "Wave" in _titles() and str(lib.root / "Ana Moss" / "Waves") in fake.paths.values()
    # a folder removed: the kernel drops its watch, the folder above is scanned
    waves = str(lib.root / "Ana Moss" / "Waves")
    for name in os.listdir(waves):
        os.remove(os.path.join(waves, name))
    os.rmdir(waves)
    fake.change(waves, live_folders.IN_DELETE_SELF)
    fake.change(waves, live_folders.IN_IGNORED)
    fake.change(str(lib.root / "Ana Moss"), live_folders.IN_DELETE)
    _settle(w, clock)
    assert "Wave" not in _titles() and waves not in w._wd
    w.stop()
    assert fake.closed and w.status()["state"] == "off" and w.status()["folders"] == 0


def test_a_long_copy_is_scanned_at_the_longest_wait_and_a_busy_scan_waits(lib):  # noqa: F811
    seen: list[list[str]] = []
    answer = {"busy": False, "changed": False, "dirs": {}}
    w, fake, clock = _watch(scan=lambda f: seen.append(f) or dict(answer), asleep=lambda p: False)
    w.start([("Music", str(lib.root))], {})
    for _ in range(int(music_watch.MAX_DELAY_S // 10) + 1):
        fake.change(str(lib.root))
        clock.now += 10
        w.pump()
    assert seen == [[str(lib.root)]]  # once, though changes kept coming
    answer["busy"] = True
    fake.change(str(lib.root))
    _settle(w, clock)
    assert len(seen) == 2 and w.status()["pending"] == 1  # kept for the next quiet moment
    answer["busy"] = False
    clock.now += music_watch.DEBOUNCE_S
    assert w.flush() is not None and len(seen) == 3 and w.status()["pending"] == 0
    assert w.flush() is None


def test_an_overflow_or_too_many_marked_folders_walk_instead(lib, monkeypatch):  # noqa: F811
    walks: list[int] = []
    scans: list[list[str]] = []
    w, fake, clock = _watch(
        scan=lambda f: scans.append(f) or {"changed": False},
        walk=lambda: walks.append(1) or {"changed": True, "dirs": {}},
        asleep=lambda p: False,
    )
    w.start([("Music", str(lib.root))], {})
    fake.events.append((-1, live_folders.IN_Q_OVERFLOW))
    _settle(w, clock)
    assert walks == [1] and scans == []
    monkeypatch.setattr(music_watch, "MAX_PENDING", 3)
    folders = [str(lib.root / f"A{i}") for i in range(5)]
    for f in folders:
        os.mkdir(f)
        w._add(f)
        fake.change(f)
    w.pump()
    assert w.status()["pending"] == 1  # one walk instead of five folders
    fake.change(folders[0])  # more changes while it waits: still one walk
    _settle(w, clock)
    assert walks == [1, 1] and scans == []
    # a walk while a full scan runs waits too
    w._walk = lambda: {"busy": True}
    fake.events.append((-1, live_folders.IN_Q_OVERFLOW))
    _settle(w, clock)
    assert w.status()["pending"] == 1


def test_a_folder_made_before_its_watch_was_in_place_is_scanned_again(lib):  # noqa: F811
    new = lib.root / "New"
    new.mkdir()
    old = os.stat(new).st_mtime_ns - 1
    scans: list[list[str]] = []
    w, fake, clock = _watch(
        scan=lambda f: scans.append(f) or {"changed": True, "dirs": {str(new): old, "/elsewhere/x": 1}},
        asleep=lambda p: False,
    )
    w.start([("Music", str(lib.root))], {})
    fake.change(str(lib.root))
    _settle(w, clock)
    assert str(new) in fake.paths.values() and "/elsewhere/x" not in fake.paths.values()
    assert w.status()["pending"] == 1  # it changed after the scan listed it
    clock.now += music_watch.DEBOUNCE_S
    w.pump()
    assert scans[-1] == [str(new)]


def test_the_watch_falls_back_to_the_walk_with_its_reason(lib, monkeypatch):  # noqa: F811
    monkeypatch.setattr(music_watch, "network_folder", lambda path: False)
    for name in ("A", "B", "C"):
        (lib.root / name).mkdir()
    kept = {str(lib.root): [str(lib.root)] + [str(lib.root / n) for n in "ABC"]}
    roots = [("Music", str(lib.root))]
    # the kernel's watches used up
    w, fake, _clock = _watch(FakeInotify(room=2), asleep=lambda p: False)
    state = w.start(roots, kept)
    assert state["state"] == "walk" and state["reason"] == music_watch.NO_WATCHES and fake.closed
    assert not w.everywhere()
    # more folders than Kiboto may watch
    w, fake, _clock = _watch(cap=3, asleep=lambda p: False)
    state = w.start(roots, kept)
    assert state["reason"] == music_watch.TOO_MANY and state["wanted"] == 4 and state["cap"] == 3
    # a new folder found later past the cap: the walk again
    w, fake, clock = _watch(
        cap=4, scan=lambda f: {"changed": True, "dirs": {str(lib.root / "D"): 0}}, asleep=lambda p: False
    )
    (lib.root / "D").mkdir()
    assert w.start(roots, kept)["state"] == "watching"
    fake.change(str(lib.root))
    _settle(w, clock)
    assert w.status()["reason"] == music_watch.TOO_MANY
    # no inotify here, or no instances left
    for exc, reason in (
        (OSError("none"), music_watch.UNSUPPORTED),
        (OSError(errno.EMFILE, "x"), music_watch.NO_WATCHES),
    ):

        def factory(exc=exc):
            raise exc

        w = music_watch.MusicWatch(backend_factory=factory, threaded=False, asleep=lambda p: False)
        assert w.start(roots, kept)["reason"] == reason
    # a Music folder on a network drive is not watched; a sleeping one waits, keeping its watches
    monkeypatch.setattr(music_watch, "network_folder", lambda path: path.endswith("Music"))
    w, fake, _clock = _watch(asleep=lambda p: False)
    state = w.start(roots + [("Songs", str(lib.root / "A"))], {**kept, str(lib.root / "A"): [str(lib.root / "A")]})
    assert state["unwatched"] == ["Music"] and state["reason"] == music_watch.NETWORK and state["folders"] == 1
    asleep = {"on": True}
    w._asleep = lambda p: asleep["on"]
    state = w.start([("Songs", str(lib.root / "A"))], {})
    assert state["reason"] == music_watch.ASLEEP and state["folders"] == 1 and state["state"] == "watching"
    # no Music folder at all
    assert w.start([], {})["state"] == "off"


def test_the_cap_follows_the_kernels_limit(tmp_path):
    proc = tmp_path / "max_user_watches"
    proc.write_text("8192\n")
    assert music_watch.watch_cap(str(proc)) == 2048
    proc.write_text("9999999\n")
    assert music_watch.watch_cap(str(proc)) == music_watch.WATCH_CAP
    proc.write_text("x")
    assert music_watch.watch_cap(str(proc)) == music_watch.WATCH_CAP
    assert music_watch.watch_cap(str(tmp_path / "none")) == music_watch.WATCH_CAP


def test_a_network_mount_is_told_from_the_mount_table(monkeypatch):
    from backend.hardware import blockdev

    monkeypatch.setattr(blockdev, "mount_for", lambda path: {"fstype": "nfs4"})
    assert music_watch.network_folder("/mnt/music") is True
    monkeypatch.setattr(blockdev, "mount_for", lambda path: {"fstype": "zfs"})
    assert music_watch.network_folder("/mnt/music") is False
    monkeypatch.setattr(blockdev, "mount_for", lambda path: None)
    assert music_watch.network_folder("/mnt/music") is False

    def broken(path):
        raise OSError("no mount table")

    monkeypatch.setattr(blockdev, "mount_for", broken)
    assert music_watch.network_folder("/mnt/music") is False


def test_the_watch_thread_scans_in_the_background_and_ends_when_stopped(lib):  # noqa: F811
    scanned = threading.Event()
    ticks = itertools.count(0.0, 60.0)
    fake = FakeInotify()
    w = music_watch.MusicWatch(
        backend_factory=lambda: fake,
        scan=lambda f: scanned.set() or {"changed": False},
        asleep=lambda p: False,
        clock=lambda: next(ticks),  # each look at the clock is a minute later: changes are due at once
    )
    w.start([("Music", str(lib.root))], {})
    thread = w._thread
    assert thread is not None and thread.is_alive()
    w.take([(next(iter(fake.paths)), live_folders.IN_CREATE)])
    assert scanned.wait(5)
    w.stop()
    thread.join(5)
    assert not thread.is_alive() and fake.closed


# --- the scheduler's round ------------------------------------------------------------------------


def test_the_round_scans_at_night_else_walks(lib, monkeypatch):  # noqa: F811
    from backend import timing

    ran: list[str] = []
    monkeypatch.setattr(ml, "scan", lambda now=None: ran.append("full"))
    monkeypatch.setattr(ml, "walk", lambda now=None: ran.append("walk"))
    night = {"day": ""}
    monkeypatch.setattr(timing, "day_of", lambda at, now, window=300.0: night["day"])
    assert music_watch.look(10_000.0) == "full"  # never scanned whole
    with ml.db(write=True) as conn:
        conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('scanned_at', '10000')")
    assert music_watch.look(13_600.0) == "walk"
    night["day"] = "2026-12-22"
    assert music_watch.night(17_200.0) and music_watch.look(17_200.0) == "full"
    assert not music_watch.night(17_260.0)  # done for that night
    night["day"] = ""
    assert music_watch.look(10_000.0 + music_watch.FULL_CATCHUP_S) == "full"  # a NAS that is off at night
    # every Music folder watched: the walk runs every six hours, not every hour
    monkeypatch.setattr(music_watch.WATCH, "everywhere", lambda: True)
    assert music_watch.look(13_600.0) == ""
    assert music_watch.look(10_000.0 + music_watch.WALK_WATCHED_S) == "walk"
    assert ran == ["full", "walk", "full", "full", "walk"]


def test_the_hourly_look_comes_at_night_too_while_on(lib, monkeypatch):  # noqa: F811
    monkeypatch.setattr(music_phones, "is_on", lambda: True)
    monkeypatch.setattr(music_watch, "night", lambda now: now >= 5000.0)
    assert music_phones.due(4000.0) is True and music_phones.due(4100.0) is False
    assert music_phones.due(5000.0) is True  # the night's full scan does not wait for the hour
    looked: list[float] = []
    monkeypatch.setattr(music_watch, "look", lambda now=None: looked.append(now))
    music_phones.tick(6000.0)
    assert looked == [6000.0]


def test_the_switch_starts_and_stops_the_watch_and_the_card_tells_it(client, auth_headers, lib, monkeypatch):  # noqa: F811
    from backend.api import music_own

    monkeypatch.setattr(music_watch, "network_folder", lambda path: False)
    fake = FakeInotify()
    monkeypatch.setattr(music_watch, "WATCH", music_watch.MusicWatch(backend_factory=lambda: fake, threaded=False))
    monkeypatch.setattr(music_own, "_scan_soon", music_watch.scan_and_watch)  # at once, not on a thread
    _song(lib.root, "Ana Moss/Tides/01.mp3", "Low tide")
    r = client.put("/api/music/own", json={"on": True}, headers=auth_headers)
    assert r.status_code == 200
    state = client.get("/api/music/own", headers=auth_headers).json()
    assert state["watch"]["state"] == "watching" and state["watch"]["folders"] == 3
    assert state["songs"] == 1 and state["walked_at"] is None
    client.put("/api/music/own", json={"on": False}, headers=auth_headers)
    assert music_watch.status()["state"] == "off" and fake.closed


# --- the real inotify (Linux) ---------------------------------------------------------------------


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="inotify is Linux's (CI runs this)")
def test_the_real_inotify_brings_a_copied_song_in(lib, monkeypatch):  # noqa: F811
    monkeypatch.setattr(music_watch, "network_folder", lambda path: False)
    monkeypatch.setattr(music_watch, "DEBOUNCE_S", 0.0)
    _song(lib.root, "Ana Moss/Tides/01.mp3", "Low tide")
    ml.scan(now=1000.0)
    w = music_watch.MusicWatch(threaded=False, asleep=lambda p: False)
    assert w.start(_roots(), ml.kept_folders())["state"] == "watching"
    try:
        _song(lib.root, "Ana Moss/Tides/02.mp3", "High tide", track="2")
        _song(lib.root, "Den Trio/Night Bus/01.mp3", "Last stop", album="Night Bus", artist="Den Trio")
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline and _titles() != ["High tide", "Last stop", "Low tide"]:
            w.pump(0.2)
        assert _titles() == ["High tide", "Last stop", "Low tide"]
        assert str(lib.root / "Den Trio" / "Night Bus") in w._wd  # the new album's folder is watched
    finally:
        w.stop()
