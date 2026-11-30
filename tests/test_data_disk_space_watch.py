"""The disk with Kiboto's data is watched and each change is told once (data_health)."""

from collections import namedtuple

from backend.services import data_health, scheduler

Usage = namedtuple("Usage", "total used free")


def test_low_then_critical_then_room_again(monkeypatch, tmp_path):
    sent = []
    free = {"b": 50 * 10**9}
    monkeypatch.setattr(data_health.shutil, "disk_usage", lambda p: Usage(100 * 10**9, 0, free["b"]))
    monkeypatch.setitem(data_health._SPACE, "state", "ok")
    send = lambda title, msg, **k: sent.append((k["level"], k["text"]["title_key"]))  # noqa: E731
    assert data_health.watch_data_dir_space(str(tmp_path), send) == "ok" and sent == []
    free["b"] = 4 * 10**9  # under 5 %
    assert data_health.watch_data_dir_space(str(tmp_path), send) == "low"
    assert data_health.watch_data_dir_space(str(tmp_path), send) == "low"  # told once
    free["b"] = 50 * 10**6
    assert data_health.watch_data_dir_space(str(tmp_path), send) == "critical"
    free["b"] = 30 * 10**9
    assert data_health.watch_data_dir_space(str(tmp_path), send) == "ok"
    assert sent == [
        ("warning", "alert.data_disk_low.title"),
        ("critical", "alert.data_disk_low.title"),
        ("info", "alert.data_disk_ok.title"),
    ]


def test_an_unreadable_disk_changes_nothing(monkeypatch, tmp_path):
    def broken(p):
        raise OSError("gone")

    monkeypatch.setattr(data_health.shutil, "disk_usage", broken)
    monkeypatch.setitem(data_health._SPACE, "state", "low")
    assert data_health.watch_data_dir_space(str(tmp_path), lambda *a, **k: None) == "low"


def test_the_scheduler_looks_every_ten_minutes(monkeypatch):
    looks = []
    monkeypatch.setattr(data_health, "watch_data_dir_space", lambda: looks.append(1))
    monkeypatch.setitem(scheduler._DATA_SPACE, "at", 0.0)
    scheduler._maybe_watch_data_space(1000.0)
    scheduler._maybe_watch_data_space(1100.0)
    scheduler._maybe_watch_data_space(1000.0 + scheduler.DATA_SPACE_EVERY_SECS)
    assert looks == [1, 1]
