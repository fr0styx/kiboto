"""E10: a person whose space is nearly full hears it before an upload is refused, and so do the
administrators. Once a day; told once per crossing; a home on a sleeping disk is not read."""

import pytest

from backend.services import user_spaces


@pytest.fixture
def homes(tmp_path, monkeypatch):
    from backend import config

    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path / "data"))
    (tmp_path / "data").mkdir()
    for name in ("anna", "ben", "sleepy"):
        (tmp_path / "homes" / name).mkdir(parents=True)
    monkeypatch.setattr(user_spaces, "home_of", lambda name: str(tmp_path / "homes" / name))
    used = {"anna": 95, "ben": 50, "sleepy": 99}
    monkeypatch.setattr(user_spaces, "usage", lambda name, fresh=False: used[name])
    monkeypatch.setattr(user_spaces, "_home_asleep", lambda home: home.endswith("sleepy"))
    told = []
    monkeypatch.setattr(user_spaces, "_tell_near_full", lambda name, u, q, role: told.append((name, u, q, role)))
    return used, told


PEOPLE = [
    {"username": "anna", "storage_quota_bytes": 100, "role_id": "user"},
    {"username": "ben", "storage_quota_bytes": 100, "role_id": "user"},
    {"username": "sleepy", "storage_quota_bytes": 100, "role_id": "user"},
    {"username": "free", "storage_quota_bytes": 0},
]


def test_told_once_at_ninety_percent_and_again_only_after_falling_back(homes):
    used, told = homes
    assert user_spaces.warn_near_full(PEOPLE) == ["anna"]
    assert told == [("anna", 95, 100, "user")]
    assert user_spaces.warn_near_full(PEOPLE) == []  # the next day: still full, not told again
    used["anna"] = 88  # tidied a little: between the two marks, still counted as told
    assert user_spaces.warn_near_full(PEOPLE) == []
    used["anna"] = 80
    user_spaces.warn_near_full(PEOPLE)
    used["anna"] = 91
    assert user_spaces.warn_near_full(PEOPLE) == ["anna"]  # a new crossing


def test_a_sleeping_disk_is_not_read(homes):
    _, told = homes
    user_spaces.warn_near_full(PEOPLE)
    assert "sleepy" not in [t[0] for t in told]


def test_the_alert_goes_to_admins_and_the_person_hears_it_on_their_devices(monkeypatch):
    from backend.services import notifications, web_push

    sent, pushed = [], []
    monkeypatch.setattr(notifications, "send_notification", lambda **k: sent.append(k))
    monkeypatch.setattr(notifications, "alert_language", lambda: "en")
    monkeypatch.setattr(
        web_push, "notify", lambda title, body, level="normal", users=None, **_kw: pushed.append((title, body, users))
    )
    user_spaces._tell_near_full("anna", 95 * 1024**3, 100 * 1024**3, "user")
    assert sent[0]["event_type"] == "storage" and sent[0]["level"] == "warning"
    assert sent[0]["title"] == "anna's space is 95% full"
    assert sent[0]["text"]["title_key"] == "alert.quota_near.title"
    assert pushed == [
        (
            "Your space is 95% full",
            "You have used 95 GB of 100 GB. Delete what you no longer need, or ask an administrator for more space.",
            ["anna"],
        )
    ]
    sent.clear()
    pushed.clear()
    user_spaces._tell_near_full("root", 95, 100, "superadmin")
    assert len(sent) == 1 and pushed == []  # an administrator has the alert already


def test_the_scheduler_looks_once_a_day(monkeypatch):
    from backend.services import scheduler

    calls = []
    monkeypatch.setattr(user_spaces, "warn_near_full", lambda: calls.append(1))
    monkeypatch.setattr(scheduler, "_QUOTA_CHECK", {"at": 0.0, "running": False})

    class Now:
        def __init__(self, target, daemon, name):
            self.target = target

        def start(self):
            self.target()

    monkeypatch.setattr(scheduler.threading, "Thread", Now)
    scheduler._maybe_warn_quotas(100000.0)
    scheduler._maybe_warn_quotas(100000.0 + 3600)
    assert calls == [1]
    scheduler._maybe_warn_quotas(100000.0 + scheduler.QUOTA_CHECK_EVERY_SECS + 1)
    assert calls == [1, 1]


def test_everyone_is_looked_at_by_default_and_the_inactive_or_unplaceable_are_skipped(homes, monkeypatch):
    from backend import users_db

    _, told = homes
    monkeypatch.setattr(
        users_db,
        "list_users",
        lambda: PEOPLE[:1] + [{"username": "gone", "storage_quota_bytes": 10, "status": "disabled"}],
    )
    assert user_spaces.warn_near_full() == ["anna"]

    def nowhere(name):
        raise ValueError("outside the homes")

    monkeypatch.setattr(user_spaces, "home_of", nowhere)
    assert user_spaces.warn_near_full([{"username": "../x", "storage_quota_bytes": 10}]) == []


def test_whether_a_home_sleeps_is_asked_without_waking_it(monkeypatch):
    from backend.services import rag_standby

    monkeypatch.setattr(rag_standby, "is_backing_disk_in_standby", lambda path: path == "/a")
    assert user_spaces._home_asleep("/a") is True
    assert user_spaces._home_asleep("/b") is False

    def broken(path):
        raise OSError("no such device")

    monkeypatch.setattr(rag_standby, "is_backing_disk_in_standby", broken)
    assert user_spaces._home_asleep("/a") is True  # can't tell: the disk is left alone


def test_a_failed_push_still_leaves_the_alert(monkeypatch):
    from backend.services import notifications, web_push

    sent = []
    monkeypatch.setattr(notifications, "send_notification", lambda **k: sent.append(k))
    monkeypatch.setattr(notifications, "alert_language", lambda: "en")

    def down(*a, **k):
        raise OSError("push service unreachable")

    monkeypatch.setattr(web_push, "notify", down)
    user_spaces._tell_near_full("anna", 95, 100, "user")
    assert len(sent) == 1
