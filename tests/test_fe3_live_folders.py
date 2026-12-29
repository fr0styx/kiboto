"""Live folders (ADR 0019): one watch per folder while windows show it, leases, caps, debounced
`dir_changed` events with the disk's sleep state, and the routes."""

import os
import struct
from unittest.mock import patch

import pytest

from backend.api.files import tasks
from backend.services import live_folders as lf
from backend.services import ransomware_guard


class FakeBackend:
    def __init__(self):
        self.added: dict[int, str] = {}
        self.removed: list[int] = []
        self.events: list[tuple[int, int]] = []
        self.closed = False
        self._next = 1

    def add(self, path):
        if path.endswith("refused"):
            return None
        wd = self._next
        self._next += 1
        self.added[wd] = path
        return wd

    def remove(self, wd):
        self.removed.append(wd)

    def read(self, timeout):
        out, self.events = self.events, []
        return out

    def close(self):
        self.closed = True


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


@pytest.fixture
def live():
    backend = FakeBackend()
    sent = []
    clock = Clock()
    asleep = set()
    folders = lf.LiveFolders(
        backend_factory=lambda: backend,
        emit=lambda dirs, people, sleeping: sent.append((dirs, people, sleeping)),
        asleep=lambda p: p in asleep,
        clock=clock,
        threaded=False,
    )
    folders.cap = 4
    return folders, backend, sent, clock, asleep


def test_one_watch_per_folder_shared_by_windows(live):
    folders, backend, _sent, _clock, _asleep = live
    assert folders.watch("Ann", "w1", "/mnt/user/family")["live"] is True
    assert folders.watch("bob", "w2", "/mnt/user/family")["live"] is True
    assert list(backend.added.values()) == ["/mnt/user/family"]
    folders.unwatch("ann", "w1")
    assert backend.removed == []  # bob's window still shows it
    folders.unwatch("bob", "w2")
    assert backend.removed == [1]
    assert folders.unwatch("bob", "w2") is False


def test_a_window_that_moves_on_gives_its_old_folder_back(live):
    folders, backend, _sent, _clock, _asleep = live
    folders.watch("ann", "w1", "/a")
    folders.watch("ann", "w1", "/b")
    assert backend.removed == [1] and folders.status("ann")["watches"] == 1


def test_a_lease_not_renewed_ends(live):
    folders, backend, _sent, clock, _asleep = live
    folders.watch("ann", "w1", "/a")
    clock.now += lf.LEASE_SECS - 1
    folders.watch("ann", "w1", "/a")  # renewed
    clock.now += lf.LEASE_SECS - 1
    assert folders.status("ann")["mine"] == 1
    clock.now += 2
    assert folders.status("ann")["mine"] == 0 and backend.removed == [1]


def test_caps_per_person_and_per_machine(live, monkeypatch):
    folders, _backend, _sent, _clock, _asleep = live
    monkeypatch.setattr(lf, "PERSON_CAP", 2)
    assert folders.watch("ann", "w1", "/a")["live"]
    assert folders.watch("ann", "w2", "/b")["live"]
    assert folders.watch("ann", "w3", "/c") == {"live": False, "reason": "person_cap"}
    assert folders.watch("ann", "w2", "/c")["live"]  # the same window moving on is fine
    assert folders.watch("bob", "w4", "/d")["live"]
    assert folders.watch("bob", "w5", "/e")["live"]
    assert folders.watch("cat", "w6", "/f") == {"live": False, "reason": "machine_cap"}
    assert folders.watch("cat", "w6", "/a")["live"]  # a folder already watched costs nothing


def test_no_inotify_means_nothing_is_watched():
    def broken():
        raise OSError("no inotify here")

    folders = lf.LiveFolders(backend_factory=broken, emit=lambda *a: None, threaded=False)
    assert folders.watch("ann", "w1", "/a") == {"live": False, "reason": "unsupported"}
    assert folders.status("ann")["supported"] is False


def test_a_folder_the_kernel_refuses(live):
    folders, _backend, _sent, _clock, _asleep = live
    assert folders.watch("ann", "w1", "/x/refused") == {"live": False, "reason": "failed"}


def test_changes_are_told_once_quietly_and_to_the_followers_only(live):
    folders, backend, sent, clock, asleep = live
    folders.watch("ann", "w1", "/a")
    folders.watch("bob", "w2", "/a")
    folders.watch("cat", "w3", "/b")
    folders.take([(1, lf.IN_CREATE), (1, lf.IN_CLOSE_WRITE)])
    assert folders.flush() == []  # not quiet long enough yet
    clock.now += lf.DEBOUNCE_SECS
    assert folders.flush() == ["/a"]
    assert sent == [(["/a"], ["ann", "bob"], False)]
    asleep.add("/b")
    folders.take([(2, lf.IN_DELETE)])
    clock.now += lf.DEBOUNCE_SECS
    folders.flush()
    assert sent[-1] == (["/b"], ["cat"], True)  # its disk sleeps now: the window offers Refresh


def test_a_long_copy_is_told_every_few_seconds(live):
    folders, _backend, sent, clock, _asleep = live
    folders.watch("ann", "w1", "/a")
    for _ in range(5):
        folders.take([(1, lf.IN_CLOSE_WRITE)])
        clock.now += 0.45
        folders.flush()
    assert sent == [(["/a"], ["ann"], False)]  # after MAX_DELAY_SECS, though files kept changing


def test_an_overflow_marks_every_folder_and_a_removed_folder_drops_its_watch(live):
    folders, backend, sent, clock, _asleep = live
    folders.watch("ann", "w1", "/a")
    folders.watch("ann", "w2", "/b")
    folders.take([(-1, lf.IN_Q_OVERFLOW)])
    clock.now += 1
    assert sorted(folders.flush()) == ["/a", "/b"]
    folders.take([(1, lf.IN_DELETE_SELF), (1, lf.IN_IGNORED), (99, lf.IN_CREATE)])
    assert folders.status("ann")["watches"] == 1 and 1 in backend.removed
    clock.now += 1
    assert folders.flush() == ["/a"]


def test_pump_reads_and_closes_when_idle(live):
    folders, backend, sent, clock, _asleep = live
    folders.watch("ann", "w1", "/a")
    backend.events = [(1, lf.IN_MOVED_TO)]
    assert folders.pump(0) is True
    clock.now += 1
    folders.pump(0)
    assert sent == [(["/a"], ["ann"], False)]
    folders.unwatch("ann", "w1")
    assert folders.pump(0) is False and backend.closed


def test_parse_events_reads_names_of_any_length():
    data = struct.pack("iIII", 3, lf.IN_CREATE, 0, 8) + b"new.txt\0" + struct.pack("iIII", 4, lf.IN_DELETE, 0, 0)
    assert lf.parse_events(data) == [(3, lf.IN_CREATE), (4, lf.IN_DELETE)]


def test_unraid_shared_folders_carry_the_mover_note(live):
    folders, _backend, _sent, _clock, _asleep = live
    assert folders.watch("ann", "w1", "/mnt/user/family")["note"] == "unraid_mover"
    assert folders.watch("ann", "w2", "/mnt/pool/family")["note"] is None


def test_machine_cap_follows_the_kernel(tmp_path):
    proc = tmp_path / "max_user_watches"
    proc.write_text("8192\n")
    assert lf.machine_cap(str(proc)) == lf.MACHINE_CAP
    proc.write_text("400\n")
    assert lf.machine_cap(str(proc)) == 100
    proc.write_text("20\n")
    assert lf.machine_cap(str(proc)) == 16
    assert lf.machine_cap(str(tmp_path / "missing")) == lf.MACHINE_CAP


def test_the_stream_gives_a_change_to_its_followers_only():
    event = {"event": "dir_changed", "dirs": ["/a"], "asleep": False, "to": ["ann"]}
    assert tasks._for_me(event, None, "ann") == {"event": "dir_changed", "dirs": ["/a"], "asleep": False}
    assert tasks._for_me(event, None, "bob") is None  # an administrator too: not theirs
    assert tasks._for_me({"event": "fs_change", "dirs": [], "owner": "ann"}, "bob", "bob") is None
    assert tasks._for_me({"event": "fs_change", "dirs": [], "owner": "ann"}, None, "admin") is not None


def test_notify_live_sends_dir_changed():
    from backend.services import listing_cache
    from backend.services.fs_transfer import transfer_manager

    sent, dropped = [], []
    with (
        patch.object(transfer_manager, "_send", sent.append),
        patch.object(listing_cache, "invalidate", dropped.append),
    ):
        lf.tell_windows(["/a"], ["ann"], True)
        lf.tell_windows(["/b"], ["ann"], False)
    assert sent[0] == {"event": "dir_changed", "dirs": ["/a"], "asleep": True, "to": ["ann"]}
    assert dropped == [["/b"]]  # a sleeping disk's listing is left alone


# --- routes -----------------------------------------------------------------------------------


@pytest.fixture
def routed(live, tmp_path, monkeypatch):
    folders = live[0]
    monkeypatch.setattr(lf, "LIVE", folders)
    root = tmp_path / "share"
    (root / "docs").mkdir(parents=True)
    with patch("backend.config.ALLOWED_BROWSE_ROOTS", [str(root)]):
        yield folders, root


def test_watch_route_follows_an_awake_folder(client, auth_headers, routed, monkeypatch):
    folders, root = routed
    monkeypatch.setattr(lf, "disk_asleep", lambda _p: False)
    res = client.post(
        "/api/fs/live/watch", json={"path": str(root / "docs"), "window": "tab1-win1"}, headers=auth_headers
    )
    assert res.status_code == 200, res.text
    assert res.json()["live"] is True and res.json()["lease"] == lf.LEASE_SECS
    status = client.get("/api/fs/live", headers=auth_headers).json()
    assert status["mine"] == 1 and status["per_person"] == lf.PERSON_CAP
    off = client.post("/api/fs/live/unwatch", json={"window": "tab1-win1"}, headers=auth_headers)
    assert off.json() == {"status": "ok", "stopped": True}


def test_watch_route_never_looks_at_a_sleeping_disk(client, auth_headers, routed, monkeypatch):
    _folders, root = routed
    monkeypatch.setattr(lf, "disk_asleep", lambda _p: True)
    ransomware_guard.get_guard()  # made with the first file written, and looks through the shares then
    isdir = os.path.isdir

    def looks(path):  # Kiboto's own folders are looked at with the first request of a process
        assert not str(path).startswith(str(root)), "looked at the disk"
        return isdir(path)

    with patch("os.path.isdir", side_effect=looks):
        res = client.post(
            "/api/fs/live/watch", json={"path": str(root / "docs"), "window": "tab1-win1"}, headers=auth_headers
        )
    assert res.json() == {"live": False, "reason": "asleep", "note": None}


def test_watch_route_checks_the_folder(client, auth_headers, routed, monkeypatch):
    _folders, root = routed
    monkeypatch.setattr(lf, "disk_asleep", lambda _p: False)
    gone = client.post(
        "/api/fs/live/watch", json={"path": str(root / "nope"), "window": "tab1-win1"}, headers=auth_headers
    )
    assert gone.status_code == 404
    outside = client.post("/api/fs/live/watch", json={"path": "/etc", "window": "tab1-win1"}, headers=auth_headers)
    assert outside.status_code in (400, 403)
    relative = client.post("/api/fs/live/watch", json={"path": "docs", "window": "tab1-win1"}, headers=auth_headers)
    assert relative.json()["live"] is False
    bad = client.post("/api/fs/live/watch", json={"path": str(root), "window": "<x>"}, headers=auth_headers)
    assert bad.status_code == 422


def test_disk_asleep_asks_without_waking(monkeypatch):
    import backend.services.rag_standby as standby

    monkeypatch.setattr(standby, "is_backing_disk_in_standby", lambda p: p == "/mnt/disk1/a")
    assert lf.disk_asleep("/mnt/disk1/a") is True and lf.disk_asleep("/mnt/disk2/a") is False

    def boom(_p):
        raise OSError("no")

    monkeypatch.setattr(standby, "is_backing_disk_in_standby", boom)
    assert lf.disk_asleep("/x") is False
