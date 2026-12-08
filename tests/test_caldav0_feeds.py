"""CalDAV plan step 0: subscribed feeds show repeating events and real time zones; the .ics export escapes,
folds and carries a time zone (backend/services/ical_items.py, backend/api/calendar.py)."""

import datetime as dt
from unittest.mock import patch

import pytest

from backend.api import calendar
from backend.services import ical, ical_items

NOW = dt.datetime(2026, 3, 1, 12, tzinfo=dt.UTC)


@pytest.fixture(autouse=True)
def _calendar_file(tmp_path, monkeypatch):
    monkeypatch.setattr("backend.api.calendar.CALENDAR_DATA_FILE", str(tmp_path / "calendar_data.json"))
    monkeypatch.setattr("backend.api.calendar.DATA_DIR", str(tmp_path))


@pytest.fixture
def home(monkeypatch):
    """The household lives in New York unless a test says otherwise."""

    def set_zone(zone: str) -> None:
        monkeypatch.setattr("backend.services.identity.get_identity", lambda: {"timezone": zone})

    set_zone("America/New_York")
    return set_zone


def ics(*events: str, extra: str = "") -> str:
    body = "".join(f"BEGIN:VEVENT\r\n{e.strip()}\r\nEND:VEVENT\r\n" for e in events)
    return f"BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//Test//EN\r\n{extra}{body}END:VCALENDAR\r\n"


def items(text: str, now: dt.datetime = NOW):
    return ical_items.feed_items(text, "f1", "School", "#123456", now=now)


def ev(*lines: str) -> str:
    return "\r\n".join(lines)


def test_weekly_feed_event_shows_every_week_in_the_window(home):
    text = ics(ev("UID:w@x", "SUMMARY:Swim", "DTSTART;TZID=America/New_York:20260105T170000", "RRULE:FREQ=WEEKLY"))
    got = items(text)
    dates = [i["date"] for i in got]
    first = (NOW - dt.timedelta(days=ical_items.PAST_DAYS)).date()
    last = (NOW + dt.timedelta(days=ical_items.AHEAD_DAYS)).date()
    assert dates[0] == "2026-01-05" and dates == sorted(dates)
    assert all(first.isoformat() <= d <= last.isoformat() for d in dates)
    assert len(dates) == len({d for d in dates}) and len(dates) == 61  # 5 Jan 2026 to the window's end in March 2027
    steps = {(dt.date.fromisoformat(b) - dt.date.fromisoformat(a)).days for a, b in zip(dates, dates[1:], strict=False)}
    assert steps == {7}
    assert {i["time"] for i in got} == {"17:00"}  # the hour stays across the change on 8 March
    sample = got[0]
    assert sample["feed_id"] == "f1" and sample["feed_name"] == "School" and sample["feed_color"] == "#123456"
    assert sample["type"] == "event" and sample["source"] == "synced" and sample["completed"] is False
    assert sample["uid"] == "w@x" and sample["title"] == "Swim" and "unsupported_repeat" not in sample
    assert len({i["id"] for i in got}) == len(got)


def test_tzid_feed_lands_at_the_household_time(home):
    text = ics(
        ev(
            "UID:b@x",
            "SUMMARY:Call with Berlin",
            "DTSTART;TZID=Europe/Berlin:20260320T180000",
            "DTEND;TZID=Europe/Berlin:20260320T193000",
        ),
        ev("UID:u@x", "SUMMARY:UTC", "DTSTART:20260320T120000Z", "DURATION:PT45M"),
        ev("UID:f@x", "SUMMARY:Floating", "DTSTART:20260320T080000"),
        ev("UID:o@x", "SUMMARY:Outlook", "DTSTART;TZID=W. Europe Standard Time:20260710T090000"),
        ev("UID:d@x", "SUMMARY:All day", "DTSTART;VALUE=DATE:20260321", "DTEND;VALUE=DATE:20260322"),
    )
    got = {i["title"]: i for i in items(text)}
    # Berlin is still on winter time (UTC+1) on 20 March; New York is already on summer time (UTC-4)
    assert (got["Call with Berlin"]["date"], got["Call with Berlin"]["time"]) == ("2026-03-20", "13:00")
    assert got["Call with Berlin"]["end_time"] == "14:30"
    assert (got["UTC"]["time"], got["UTC"]["end_time"]) == ("08:00", "08:45")
    assert got["Floating"]["time"] == "08:00"
    assert got["Outlook"]["time"] == "03:00"
    assert (got["All day"]["date"], got["All day"]["time"]) == ("2026-03-21", "")
    assert "end_time" not in got["All day"]
    home("Asia/Tokyo")
    late = {i["title"]: i for i in items(text)}
    assert (late["UTC"]["date"], late["UTC"]["time"]) == ("2026-03-20", "21:00")


def test_overrides_exdates_and_cancelled(home):
    master = ev(
        "UID:s@x",
        "SUMMARY:Practice",
        "DESCRIPTION:Bring water\\, a towel",
        "LOCATION:Gym\\; hall B",
        "DTSTART;TZID=America/New_York:20260302T160000",
        "RRULE:FREQ=WEEKLY;COUNT=4",
        "EXDATE;TZID=America/New_York:20260309T160000",
    )
    moved = ev(
        "UID:s@x",
        "SUMMARY:Practice (moved)",
        "RECURRENCE-ID;TZID=America/New_York:20260316T160000",
        "DTSTART;TZID=America/New_York:20260317T180000",
    )
    cancelled = ev(
        "UID:s@x",
        "SUMMARY:Practice",
        "STATUS:CANCELLED",
        "RECURRENCE-ID;TZID=America/New_York:20260323T160000",
        "DTSTART;TZID=America/New_York:20260323T160000",
    )
    got = [(i["date"], i["time"], i["title"]) for i in items(ics(master, moved, cancelled))]
    assert sorted(got) == [("2026-03-02", "16:00", "Practice"), ("2026-03-17", "18:00", "Practice (moved)")]
    first = items(ics(master))[0]
    assert first["description"] == "Bring water, a towel" and first["location"] == "Gym; hall B"
    # a changed start whose series is not in the feed still shows; one far outside the window does not
    far = moved.replace("20260317T180000", "20300317T180000").replace("UID:s@x", "UID:t@x")
    lone = items(ics(moved.replace("UID:s@x", "UID:o@x"), far))
    assert [i["title"] for i in lone] == ["Practice (moved)"]


def test_unsupported_and_odd_events(home):
    text = ics(
        ev("UID:h@x", "SUMMARY:Hourly", "DTSTART:20260301T100000Z", "RRULE:FREQ=HOURLY"),
        ev("UID:n@x", "DTSTART:20260301T100000Z"),  # no title: left out, as before
        ev("UID:z@x", "SUMMARY:No start"),
        ev("UID:" + "x" * 2000, "SUMMARY:Bad UID", "DTSTART:20260301T100000Z"),
        ev("SUMMARY:No UID", "DTSTART;VALUE=DATE:20260305", "RDATE;VALUE=DATE:20260306"),
        ev("UID:m@x", "SUMMARY:Mixed end", "DTSTART;VALUE=DATE:20260307", "DTEND:20260307T100000Z"),
        ev("UID:q@x", "SUMMARY:Bad duration", "DTSTART:20260308T100000Z", "DURATION:soon"),
        ev("UID:e@x", "SUMMARY:Old single", "DTSTART;VALUE=DATE:19990101"),
    )
    got = {}
    for i in items(text):
        got.setdefault(i["title"], []).append(i)
    assert got["Hourly"][0]["unsupported_repeat"] is True and len(got["Hourly"]) == 1
    assert [i["date"] for i in got["No UID"]] == ["2026-03-05", "2026-03-06"]
    assert "end_time" not in got["Mixed end"][0] and "end_time" not in got["Bad duration"][0]
    assert got["Old single"][0]["date"] == "1999-01-01"  # a single event shows whenever it is
    assert set(got) == {"Hourly", "No UID", "Mixed end", "Bad duration", "Old single"}


def test_durations():
    d = ical_items._duration
    assert d("PT1H30M") == dt.timedelta(minutes=90)
    assert d("P1W") == dt.timedelta(weeks=1)
    assert d("P1DT2H") == dt.timedelta(days=1, hours=2)
    assert d("-PT15M") == dt.timedelta(minutes=-15)
    assert d("+PT10S") == dt.timedelta(seconds=10)
    assert d("PT") == dt.timedelta(0)
    for bad in ("", "1H", "P1H", "PT5", "PX", "P" + "1" * 40 + "D"):
        assert d(bad) is None


def test_too_many_items_are_cut(home, monkeypatch):
    monkeypatch.setattr(ical_items, "MAX_ITEMS", 5)
    daily = ics(ev("UID:a@x", "SUMMARY:Daily", "DTSTART:20260301T100000Z", "RRULE:FREQ=DAILY"))
    assert len(items(daily)) == 5
    singles = ics(*(ev(f"UID:{n}@x", "SUMMARY:One", "DTSTART:20260301T100000Z") for n in range(4)))
    overrides = "".join(
        f"BEGIN:VEVENT\r\nUID:o{n}@x\r\nSUMMARY:Moved\r\nRECURRENCE-ID:20260301T100000Z\r\n"
        "DTSTART:20260302T100000Z\r\nEND:VEVENT\r\n"
        for n in range(4)
    )
    assert len(items(singles.replace("END:VCALENDAR", overrides + "END:VCALENDAR"))) == 5


def test_a_feed_that_is_not_a_calendar_is_refused():
    with pytest.raises(ical.ICalError):
        items("<html>not a calendar</html>")


def test_parse_ics_content_keeps_its_signature(home):
    got = calendar._parse_ics_content(
        ics(ev("UID:a@x", "SUMMARY:A", "DTSTART:20261019T150000Z")), feed_id="f", feed_name="N", feed_color="#fff"
    )
    assert got[0]["date"] == "2026-10-19" and got[0]["time"] == "11:00" and got[0]["feed_name"] == "N"


def test_feed_sync_through_the_api(client, auth_headers, home):
    home("UTC")
    body = ics(
        ev("UID:w@x", "SUMMARY:Weekly", "DTSTART:20990105T150000Z", "RRULE:FREQ=WEEKLY;COUNT=3"),
        ev("UID:one@x", "SUMMARY:Once", "DTSTART;TZID=Europe/Berlin:20990110T100000"),
    )
    later = dt.datetime(2099, 1, 1, tzinfo=dt.UTC)
    real = ical_items.feed_items

    def at_2099(*a, **k):
        return real(*a, now=later)

    with (
        patch("backend.api.calendar.validate_public_url", return_value=(True, "")),
        patch(
            "backend.services.safe_fetch.safe_fetch",
            return_value=(200, {"content-type": "text/calendar"}, body.encode()),
        ),
        patch("backend.services.ical_items.feed_items", side_effect=at_2099),
    ):
        res = client.post(
            "/api/calendar/feeds",
            json={"name": "Club", "url": "https://calendar.example.org/club.ics", "color": "#38bdf8"},
            headers=auth_headers,
        )
    assert res.status_code == 200
    events = client.get("/api/calendar/events?start_date=2099-01-01&end_date=2099-01-31", headers=auth_headers).json()
    got = [(e["date"], e["time"], e["title"]) for e in events["events"]]
    assert got == [
        ("2099-01-05", "15:00", "Weekly"),
        ("2099-01-10", "09:00", "Once"),
        ("2099-01-12", "15:00", "Weekly"),
        ("2099-01-19", "15:00", "Weekly"),
    ]
    assert client.get("/api/calendar/feeds", headers=auth_headers).json()["feeds"][0]["event_count"] == 4


# --- export ----------------------------------------------------------------------------------------


def test_export_escapes_folds_and_carries_the_zone(client, auth_headers, home):
    home("Europe/Berlin")
    title = "Dinner, then movies; bring snacks\\"
    notes = [
        {"date": "2026-07-01", "time": "18:30", "title": title, "description": "Line one\nLine two, three"},
        {"date": "2026-07-02", "title": "All day " + "ä" * 60, "category": "Home, family"},
    ]
    for note in notes:
        assert client.post("/api/calendar/notes", json=note, headers=auth_headers).status_code == 200
    res = client.get("/api/calendar/export", headers=auth_headers)
    assert res.status_code == 200 and "text/calendar" in res.headers["content-type"]
    assert "kiboto_calendar.ics" in res.headers["content-disposition"]
    raw = res.content.decode("utf-8")
    assert raw.endswith("\r\n") and "\n" not in raw.replace("\r\n", "")
    assert all(len(line.encode("utf-8")) <= 75 for line in raw.split("\r\n"))
    root = ical.parse(raw)
    assert root.value("PRODID") == "-//Kiboto//Desktop Calendar 1.0//EN"
    assert root.subs("VTIMEZONE")[0].value("TZID") == "Europe/Berlin"
    timed, allday = root.subs("VEVENT")
    assert timed.text("SUMMARY") == title  # the round trip gives the title back unchanged
    assert timed.text("DESCRIPTION") == "Line one\nLine two, three"
    assert timed.value("UID").endswith("@kiboto.local") and timed.value("DTSTAMP").endswith("Z")
    assert timed.get("DTSTART").param("TZID") == "Europe/Berlin" and timed.value("DTSTART") == "20260701T183000"
    assert allday.get("DTSTART").param("VALUE") == "DATE" and allday.value("DTSTART") == "20260702"
    assert allday.text("CATEGORIES") == "Home, family" and "Home\\, family" in allday.value("CATEGORIES")
    assert allday.text("SUMMARY") == "All day " + "ä" * 60


def test_export_text_details():
    now = dt.datetime(2026, 1, 1, tzinfo=dt.UTC)
    text = ical_items.export_text(
        [
            {"id": "a", "date": "2026-05-01", "time": "7:5", "title": "Odd time", "completed": True},
            {"id": "b\x01c", "date": "not a date", "title": "Skipped"},
            {"id": "", "date": "2026-05-02", "time": "08:00"},
        ],
        "Nowhere/Land",
        now=now,
    )
    root = ical.parse(text)
    odd, untitled = root.subs("VEVENT")
    assert odd.value("DTSTART") == "20260501" and odd.value("STATUS") == "COMPLETED"  # no valid time: all day
    assert odd.value("UID") == "a@kiboto.local" and odd.value("DTSTAMP") == "20260101T000000Z"
    assert untitled.text("SUMMARY") == "Note" and untitled.get("DTSTART").param("TZID") == "UTC"
    assert untitled.value("UID").endswith("@kiboto.local") and len(untitled.value("UID")) > 20
    assert root.subs("VTIMEZONE")[0].value("TZID") == "UTC" and root.value("X-WR-TIMEZONE") == "UTC"
    assert not ical.parse(ical_items.export_text([], "UTC", now=now)).subs("VTIMEZONE")
