"""setcv-b: when the monthly health checks run. A household setting (day and hour) that keeps
today's behaviour until it is changed: 30 days after a pool's last check, at three at night."""

import datetime as dt
import time
from types import SimpleNamespace

import pytest

from backend.services import jobs_schedule
from backend.services import protection_jobs as pj

DAY = 86400


@pytest.fixture
def when_file(tmp_path, monkeypatch):
    path = tmp_path / "scrub_when.json"
    monkeypatch.setattr(pj, "_when_file", lambda: str(path))
    return path


def _at(y, m, d, h=3, minute=5):
    return time.mktime((y, m, d, h, minute, 0, 0, 0, -1))


def test_unset_it_is_as_before(when_file):
    assert pj.scrub_when() == {"day": "rolling", "hour": pj.SCRUB_HOUR}
    when_file.write_text('{"day": "first-mon", "hour": 99}')
    assert pj.scrub_when() == {"day": "rolling", "hour": pj.SCRUB_HOUR}  # a broken file changes nothing
    when_file.write_text('["x"]')
    assert pj.scrub_when() == {"day": "rolling", "hour": pj.SCRUB_HOUR}


def test_a_day_and_an_hour_are_kept(when_file):
    assert pj.set_scrub_when("first-sun", 2) == {"day": "first-sun", "hour": 2}
    assert pj.scrub_when() == {"day": "first-sun", "hour": 2}
    assert pj.set_scrub_when("28", 0) == {"day": "28", "hour": 0}
    for day, hour in (("29", 3), ("0", 3), ("monday", 3), ("rolling", 24), ("rolling", -1)):
        with pytest.raises(ValueError):
            pj.set_scrub_when(day, hour)
    assert pj.scrub_when() == {"day": "28", "hour": 0}


def test_rolling_is_due_as_it_always_was():
    when = {"day": "rolling", "hour": 3}
    now = _at(2026, 12, 14)
    assert pj.scrub_due(now, now - 31 * DAY, when)
    assert not pj.scrub_due(now, now - 29 * DAY, when)  # too soon
    assert not pj.scrub_due(now + 3600, now - 31 * DAY, when)  # not in the hour
    assert pj.scrub_due(now, 0, when)  # never checked


def test_the_first_sunday_at_two():
    when = {"day": "first-sun", "hour": 2}
    first_sunday = _at(2027, 1, 3, 2)  # 3 Jan 2027 is a Sunday
    assert dt.date(2027, 1, 3).weekday() == 6
    assert pj.scrub_due(first_sunday, first_sunday - 25 * DAY, when)
    assert not pj.scrub_due(first_sunday, first_sunday - 10 * DAY, when)  # checked lately: not twice
    assert not pj.scrub_due(first_sunday + 7 * DAY, 0, when)  # the second Sunday
    assert not pj.scrub_due(first_sunday - DAY, 0, when)  # the Saturday before
    assert not pj.scrub_due(first_sunday + 3600, 0, when)  # past the hour


def test_a_day_of_the_month():
    when = {"day": "15", "hour": 4}
    assert pj.scrub_due(_at(2027, 2, 15, 4), 0, when)
    assert not pj.scrub_due(_at(2027, 2, 16, 4), 0, when)


def test_the_next_time_is_said_the_same_way():
    now = _at(2026, 12, 14, 12)
    since = now - 10 * DAY
    rolling = {"day": "rolling", "hour": 3}
    # unchanged from the time the calendar gave before the setting existed
    assert pj.next_scrub(now, since, rolling) == jobs_schedule.next_at(max(now, since + pj.SCRUB_EVERY_S), 3)
    nxt = pj.next_scrub(now, since, {"day": "first-sun", "hour": 2})
    d = dt.datetime.fromtimestamp(nxt)
    assert (d.weekday(), d.hour, d.minute) == (6, 2, 0) and d.day <= 7
    assert pj.scrub_due(nxt, since, {"day": "first-sun", "hour": 2})
    nxt = pj.next_scrub(now, now - DAY, {"day": "1", "hour": 0})  # checked yesterday: not on 1 Jan
    assert dt.datetime.fromtimestamp(nxt).date() == dt.date(2027, 2, 1)


def test_the_scheduler_starts_it_in_the_chosen_hour_only(when_file, tmp_path, monkeypatch):
    started = []
    pool = SimpleNamespace(id="tank", name="tank", fs_type="zfs")
    adapter = SimpleNamespace(
        get_capabilities=lambda: SimpleNamespace(can_trigger_scrub=True),
        is_storage_busy=lambda: False,
        list_pools=lambda: [pool],
        scrub_result=lambda p: {"finished_at": 0, "state": "finished"},
        trigger_scrub=lambda pid, action: started.append(pid) or {"status": "started"},
    )
    monkeypatch.setattr("backend.hardware.pal_storage.get_storage_platform", lambda: adapter)
    monkeypatch.setattr(pj, "_platform", lambda a: next(iter(pj.OWNED)))
    monkeypatch.setattr(pj, "_scrub_file", lambda: str(tmp_path / "scrubs.json"))
    monkeypatch.setattr(pj, "scrub_enabled", lambda p, s: True)
    monkeypatch.setattr(pj, "_scrub_looked", {})
    pj.set_scrub_when("first-sun", 2)
    assert pj.run_scrubs_due(_at(2027, 1, 3, 3)) == []  # three at night is not the hour now
    assert pj.run_scrubs_due(_at(2027, 1, 2, 2)) == []  # the Saturday
    assert pj.run_scrubs_due(_at(2027, 1, 3, 2)) == ["tank"]
    assert started == ["tank"]


def test_the_api_reads_and_changes_it(client, auth_headers, when_file):
    assert client.get("/api/protection/jobs", headers=auth_headers).json()["scrub_when"] == {
        "day": "rolling",
        "hour": 3,
    }
    res = client.put("/api/protection/scrub-schedule", json={"day": "first-sat", "hour": 1}, headers=auth_headers)
    assert res.status_code == 200 and res.json() == {"day": "first-sat", "hour": 1}
    assert client.get("/api/protection/jobs", headers=auth_headers).json()["scrub_when"]["day"] == "first-sat"
    for bad in ({"day": "31", "hour": 1}, {"day": "rolling", "hour": 24}, {"day": "x"}):
        assert client.put("/api/protection/scrub-schedule", json=bad, headers=auth_headers).status_code == 422
    assert client.put("/api/protection/scrub-schedule", json={"day": "1", "hour": 1}).status_code in (401, 403)
    assert pj.scrub_when()["day"] == "first-sat"  # nobody signed in changes nothing
