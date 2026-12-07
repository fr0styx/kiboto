"""A lock with under a second left still holds: the seconds left round up, never down to 0 (7 Dec 2026:
an SFTP lock let the right password in about a second early)."""

from backend.services import login_lockout


def _lock_until(key: str, until: float) -> None:
    def put(data):
        data[key] = {"count": 25, "locked_until": until, "last_seen": until}
        return None, True

    login_lockout._with_store(put)


def test_a_lock_with_part_of_a_second_left_still_holds(monkeypatch):
    key = login_lockout.account_key("sam")
    login_lockout.clear(key)
    monkeypatch.setattr(login_lockout.time, "time", lambda: 1000.0)
    _lock_until(key, 1000.4)
    assert login_lockout.remaining(key) == 1
    assert login_lockout.door_wait("Sam") == 1
    _lock_until(key, 1004.2)
    assert login_lockout.remaining(key) == 5
    _lock_until(key, 999.9)
    assert login_lockout.remaining(key) == 0
    assert login_lockout.door_wait("sam") == 0
    login_lockout.clear(key)


def test_a_name_with_no_account_rounds_up_too(monkeypatch):
    key = login_lockout.name_key("nobody")
    login_lockout.clear(key)
    monkeypatch.setattr(login_lockout.time, "time", lambda: 2000.0)
    _lock_until(key, 2000.01)
    assert login_lockout.door_wait("nobody") == 1
    login_lockout.clear(key)
