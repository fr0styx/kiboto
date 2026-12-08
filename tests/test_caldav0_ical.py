"""CalDAV plan step 0: iCalendar read and written by Kiboto's own code (ical, ical_tz, ical_rrule)."""

import datetime as dt
from zoneinfo import ZoneInfo

import pytest

from backend.services import ical, ical_rrule, ical_tz

CRLF = "\r\n"


def cal(*lines: str) -> str:
    return CRLF.join(lines) + CRLF


IOS = cal(
    "BEGIN:VCALENDAR",
    "VERSION:2.0",
    "PRODID:-//Apple Inc.//iPhone OS 18.1//EN",
    "CALSCALE:GREGORIAN",
    "BEGIN:VEVENT",
    "CREATED:20261201T101500Z",
    "DTEND;TZID=America/New_York:20261210T190000",
    "DTSTAMP:20261201T101512Z",
    "DTSTART;TZID=America/New_York:20261210T180000",
    "LAST-MODIFIED:20261201T101511Z",
    "LOCATION:Den",
    "SEQUENCE:0",
    "SUMMARY:Piano lesson",
    "UID:6C1C5E0A-1B2D-4F3A-9E8D-7A6B5C4D3E2F",
    "X-APPLE-CREATOR-IDENTITY:com.apple.mobilecal",
    "X-APPLE-TRAVEL-ADVISORY-BEHAVIOR:AUTOMATIC",
    'X-APPLE-STRUCTURED-LOCATION;VALUE=URI;X-APPLE-RADIUS=70;X-TITLE="Den, 1":geo',
    " :40.0,-75.0",
    "BEGIN:VALARM",
    "ACTION:DISPLAY",
    "DESCRIPTION:Reminder",
    "TRIGGER:-PT15M",
    "UID:0A1B2C3D-4E5F-4A6B-8C7D-9E0F1A2B3C4D",
    "X-WR-ALARMUID:0A1B2C3D-4E5F-4A6B-8C7D-9E0F1A2B3C4D",
    "END:VALARM",
    "END:VEVENT",
    "END:VCALENDAR",
)

THUNDERBIRD = cal(
    "BEGIN:VCALENDAR",
    "PRODID:-//Mozilla.org/NONSGML Mozilla Calendar V1.1//EN",
    "VERSION:2.0",
    "BEGIN:VTIMEZONE",
    "TZID:Europe/Berlin",
    "BEGIN:DAYLIGHT",
    "TZOFFSETFROM:+0100",
    "TZOFFSETTO:+0200",
    "TZNAME:CEST",
    "DTSTART:19700329T020000",
    "RRULE:FREQ=YEARLY;BYDAY=-1SU;BYMONTH=3",
    "END:DAYLIGHT",
    "BEGIN:STANDARD",
    "TZOFFSETFROM:+0200",
    "TZOFFSETTO:+0100",
    "TZNAME:CET",
    "DTSTART:19701025T030000",
    "RRULE:FREQ=YEARLY;BYDAY=-1SU;BYMONTH=10",
    "END:STANDARD",
    "END:VTIMEZONE",
    "BEGIN:VEVENT",
    "CREATED:20261120T080000Z",
    "LAST-MODIFIED:20261120T080500Z",
    "DTSTAMP:20261120T080500Z",
    "UID:4d0c7f2e-91a3-4b8e-bb11-0f2f3a4b5c6d",
    "SUMMARY:Parents' evening\\, room 4",
    'ORGANIZER;CN="Sam, the teacher":mailto:sam@example.org',
    "ATTENDEE;RSVP=TRUE;PARTSTAT=NEEDS-ACTION;ROLE=REQ-PARTICIPANT:mailto:den@",
    " example.org",
    "DTSTART;TZID=Europe/Berlin:20261203T183000",
    "DTEND;TZID=Europe/Berlin:20261203T193000",
    "X-MOZ-GENERATION:2",
    "END:VEVENT",
    "END:VCALENDAR",
)

GOOGLE = cal(
    "BEGIN:VCALENDAR",
    "PRODID:-//Google Inc//Google Calendar 70.9054//EN",
    "VERSION:2.0",
    "CALSCALE:GREGORIAN",
    "METHOD:PUBLISH",
    "X-WR-CALNAME:School",
    "X-WR-TIMEZONE:America/New_York",
    "BEGIN:VEVENT",
    "DTSTART;TZID=America/New_York:20260105T080000",
    "DTEND;TZID=America/New_York:20260105T090000",
    "RRULE:FREQ=WEEKLY;BYDAY=MO;UNTIL=20260302T130000Z",
    "EXDATE;TZID=America/New_York:20260119T080000",
    "DTSTAMP:20261201T000000Z",
    "UID:abc123def456@google.com",
    "CREATED:20251201T000000Z",
    "DESCRIPTION:Bring the reading folder.\\nAsk about the trip.",
    "LAST-MODIFIED:20251201T000000Z",
    "SEQUENCE:0",
    "STATUS:CONFIRMED",
    "SUMMARY:Reading club",
    "TRANSP:OPAQUE",
    "END:VEVENT",
    "END:VCALENDAR",
)

OUTLOOK = cal(
    "BEGIN:VCALENDAR",
    "PRODID:-//Microsoft Corporation//Outlook 16.0 MIMEDIR//EN",
    "VERSION:2.0",
    "METHOD:PUBLISH",
    "X-MS-OLK-FORCEINSPECTOROPEN:TRUE",
    "BEGIN:VTIMEZONE",
    "TZID:W. Europe Standard Time",
    "BEGIN:STANDARD",
    "DTSTART:16011028T030000",
    "RRULE:FREQ=YEARLY;BYDAY=-1SU;BYMONTH=10",
    "TZOFFSETFROM:+0200",
    "TZOFFSETTO:+0100",
    "END:STANDARD",
    "BEGIN:DAYLIGHT",
    "DTSTART:16010325T020000",
    "RRULE:FREQ=YEARLY;BYDAY=-1SU;BYMONTH=3",
    "TZOFFSETFROM:+0100",
    "TZOFFSETTO:+0200",
    "END:DAYLIGHT",
    "END:VTIMEZONE",
    "BEGIN:VEVENT",
    "CLASS:PUBLIC",
    "DTSTART;TZID=W. Europe Standard Time:20260710T090000",
    "DTEND;TZID=W. Europe Standard Time:20260710T100000",
    "DTSTAMP:20260701T120000Z",
    "SUMMARY;LANGUAGE=en-us:Dentist",
    "UID:040000008200E00074C5B7101A82E00800000000",
    "X-MICROSOFT-CDO-BUSYSTATUS:BUSY",
    "X-MICROSOFT-CDO-IMPORTANCE:1",
    "END:VEVENT",
    "END:VCALENDAR",
)


# --- round trips --------------------------------------------------------------------------------


@pytest.mark.parametrize("text", [IOS, THUNDERBIRD, GOOGLE, OUTLOOK], ids=["ios", "thunderbird", "google", "outlook"])
def test_round_trip_keeps_every_line(text):
    parsed = ical.parse(text)
    again = ical.serialize(parsed)
    assert ical.unfold(again) == ical.unfold(text)
    assert ical.serialize(ical.parse(again)) == again
    assert all(len(line.encode()) <= 75 for line in again.split(CRLF))


def test_round_trip_is_byte_for_byte_when_lines_are_short():
    assert ical.serialize(ical.parse(GOOGLE)) == GOOGLE
    assert ical.serialize(ical.parse(OUTLOOK)) == OUTLOOK


def test_tree_and_properties():
    root = ical.parse(IOS)
    ev = root.subs("VEVENT")[0]
    assert ev.subs("VALARM")[0].value("TRIGGER") == "-PT15M"
    assert ev.get("dtstart").param("tzid") == "America/New_York"
    loc = ev.get("X-APPLE-STRUCTURED-LOCATION")
    assert loc.param("X-TITLE") == "Den, 1" and loc.value == "geo:40.0,-75.0"
    tb = ical.parse(THUNDERBIRD).subs("VEVENT")[0]
    assert tb.text("SUMMARY") == "Parents' evening, room 4"
    assert tb.get("ORGANIZER").param("CN") == "Sam, the teacher"
    assert tb.get("ATTENDEE").value == "mailto:den@example.org"
    assert [c.name for c in ical.parse(THUNDERBIRD).subs("VTIMEZONE")[0].children] == ["DAYLIGHT", "STANDARD"]
    assert ev.get("NOPE") is None and ev.value("NOPE", "x") == "x" and ev.text("NOPE") == ""


def test_params_with_several_values_and_written_back():
    prop = ical.parse_line('ATTENDEE;MEMBER="mailto:a@x.org","mailto:b@x.org";CN=Den:mailto:den@x.org')
    assert prop.params[0] == ("MEMBER", ["mailto:a@x.org", "mailto:b@x.org"])
    built = ical.Property("ATTENDEE", "mailto:den@x.org", [("CN", ["Den; the tall one"]), ("ROLE", ["CHAIR"])])
    assert built.line() == 'ATTENDEE;CN="Den; the tall one";ROLE=CHAIR:mailto:den@x.org'
    assert ical.Property("X", "v", [("CN", ['say "hi"'])]).line() == "X;CN=say 'hi':v"
    assert prop.param("ROLE") is None


# --- escaping and folding -----------------------------------------------------------------------


def test_text_escaping_both_ways():
    raw = "Dinner, then movies; bring snacks\\ and\nmore\r"
    esc = ical.escape(raw)
    assert esc == "Dinner\\, then movies\\; bring snacks\\\\ and\\nmore"
    assert ical.unescape(esc) == raw.rstrip("\r")
    assert ical.unescape("a\\Nb\\x") == "a\nbx"
    assert ical.unescape("trailing\\") == "trailing\\"
    assert ical.split_list("Home,Work\\, late,x") == ["Home", "Work\\, late", "x"]


def test_folding_never_splits_a_character():
    line = "SUMMARY:" + "日本語の予定" * 20 + "é" * 30
    folded = ical.fold(line)
    physical = folded.split(CRLF)
    assert all(len(p.encode("utf-8")) <= 75 for p in physical)
    assert all(p.startswith(" ") for p in physical[1:])
    assert ical.unfold(folded) == [line]
    assert ical.fold("SHORT:x") == "SHORT:x"
    assert ical.fold("X:" + "a" * 73) == "X:" + "a" * 73  # exactly 75 octets stays one line
    assert ical.fold("X:" + "a" * 74).split(CRLF)[1] == " a"


def test_unfold_handles_tabs_lf_and_cr():
    assert ical.unfold("A:1\n\tcont\r\nB:2\rC:3\n\n") == ["A:1cont", "B:2", "C:3"]


# --- refusals and limits ------------------------------------------------------------------------


@pytest.mark.parametrize(
    "line",
    ["NOCOLON", ":novalue", "BAD NAME:x", "X;=v:x", "X;P:x", 'X;P="open:x', "X;P=a", "X;P=a,b"],
)
def test_malformed_lines_are_refused(line):
    with pytest.raises(ical.ICalError):
        ical.parse_line(line)


def test_malformed_calendars():
    for text in (
        "",
        "BEGIN:VEVENT\r\nEND:VEVENT\r\n",
        cal("BEGIN:VCALENDAR", "BEGIN:VEVENT", "END:VTODO", "END:VCALENDAR"),
        cal("BEGIN:VCALENDAR", "BEGIN:VEVENT"),
        cal("BEGIN:VCALENDAR", "BEGIN:V EVENT", "END:VCALENDAR"),
        cal("BEGIN:VCALENDAR", "garbage line", "END:VCALENDAR"),
    ):
        with pytest.raises(ical.ICalError):
            ical.parse(text)
    # a feed from the internet: the stray lines are left out, the rest is read
    lenient = ical.parse(cal("BEGIN:VCALENDAR", "garbage", "END:VTODO", "X-OK:1", "BEGIN:VEVENT"), lenient=True)
    assert lenient.value("X-OK") == "1" and lenient.subs("VEVENT")
    # text around the calendar and a second calendar are ignored
    two = ical.parse("junk\r\n" + GOOGLE + cal("BEGIN:VCALENDAR", "X-SECOND:1", "END:VCALENDAR"))
    assert two.value("X-SECOND") == ""


def test_limits():
    big = cal("BEGIN:VCALENDAR", "X-BIG:" + "a" * (ical.MAX_BYTES + 1), "END:VCALENDAR")
    with pytest.raises(ical.ICalError, match="too large"):
        ical.parse(big)
    with pytest.raises(ical.ICalError, match="too large"):
        ical.parse(big.encode())
    assert ical.parse(big, ical.FEED_LIMITS).value("X-BIG").startswith("aaa")
    many = cal("BEGIN:VCALENDAR", *(["X-A:1"] * ical.MAX_LINES), "END:VCALENDAR")
    with pytest.raises(ical.ICalError, match="lines"):
        ical.parse(many)
    props = cal("BEGIN:VCALENDAR", *(["X-A:1"] * (ical.MAX_PROPS + 1)), "END:VCALENDAR")
    with pytest.raises(ical.ICalError, match="properties"):
        ical.parse(props)
    deep = cal("BEGIN:VCALENDAR", "BEGIN:VEVENT", "BEGIN:VALARM", "BEGIN:X-DEEP", "END:X-DEEP")
    with pytest.raises(ical.ICalError, match="nested"):
        ical.parse(deep)
    for uid in ("x" * (ical.MAX_UID + 1), "a\x01b"):
        with pytest.raises(ical.ICalError, match="UID"):
            ical.parse(cal("BEGIN:VCALENDAR", "BEGIN:VEVENT", "UID:" + uid, "END:VEVENT", "END:VCALENDAR"))
    assert ical.parse(cal("BEGIN:VCALENDAR", "X-B:1", "END:VCALENDAR").encode()).value("X-B") == "1"


def test_parsing_is_linear_on_a_hostile_line():
    # a long run of parameters with no value would make a backtracking parser crawl
    line = "X" + ";P=a" * 20000
    with pytest.raises(ical.ICalError):
        ical.parse_line(line)
    assert ical.parse_line("X;" + "P=" + "a," * 5000 + "b:v").params[0][1][-1] == "b"


def test_building_components():
    root = ical.Component("VCALENDAR")
    ev = ical.Component("VEVENT")
    ev.add_text("summary", "a, b")
    ev.add("DTSTART", "20260101", [("VALUE", ["DATE"])])
    root.children.append(ev)
    assert ical.serialize(root) == cal(
        "BEGIN:VCALENDAR",
        "BEGIN:VEVENT",
        "SUMMARY:a\\, b",
        "DTSTART;VALUE=DATE:20260101",
        "END:VEVENT",
        "END:VCALENDAR",
    )
    assert ev.all("SUMMARY")[0].text == "a, b"


# --- time zones ---------------------------------------------------------------------------------


def test_tzid_names():
    assert ical_tz.iana_zone("Europe/Berlin") == ZoneInfo("Europe/Berlin")
    assert ical_tz.iana_zone('"America/New_York"') == ZoneInfo("America/New_York")
    assert ical_tz.iana_zone("/mozilla.org/20050126_1/Europe/Berlin") == ZoneInfo("Europe/Berlin")
    assert ical_tz.iana_zone("/softwarestudio.org/Olson_20011030_5/America/Argentina/Salta") == ZoneInfo(
        "America/Argentina/Salta"
    )
    assert ical_tz.iana_zone("W. Europe Standard Time") == ZoneInfo("Europe/Berlin")
    assert ical_tz.iana_zone("Pacific Standard Time") == ZoneInfo("America/Los_Angeles")
    assert ical_tz.iana_zone("SA Western Standard Time").utcoffset(dt.datetime(2026, 7, 1)) == dt.timedelta(hours=-4)
    for bad in ("", "Nowhere/Land", "../etc/passwd", "/", "x" * 200, "Custom Zone"):
        assert ical_tz.iana_zone(bad) is None
    assert ical_tz.known_name("Europe/Berlin") and not ical_tz.known_name("W. Europe Standard Time")


def test_household_zone(monkeypatch):
    monkeypatch.setattr("backend.services.identity.get_identity", lambda: {"timezone": "Asia/Tokyo"})
    assert ical_tz.household_zone_name() == "Asia/Tokyo" and ical_tz.household_zone() == ZoneInfo("Asia/Tokyo")
    monkeypatch.setattr("backend.services.identity.get_identity", lambda: {"timezone": "Not/AZone"})
    assert ical_tz.household_zone_name() == "UTC"

    def broken():
        raise OSError("unreadable")

    monkeypatch.setattr("backend.services.identity.get_identity", broken)
    assert ical_tz.household_zone_name() == "UTC"


def test_unknown_tzid_uses_its_vtimezone_block(monkeypatch):
    monkeypatch.setattr("backend.services.identity.get_identity", lambda: {"timezone": "Asia/Tokyo"})
    block = ical.parse(OUTLOOK).subs("VTIMEZONE")[0]
    block.props[0] = ical.Property("TZID", "Kiboto Test Zone")
    zone = ical_tz.resolve("Kiboto Test Zone", {"Kiboto Test Zone": block})
    assert isinstance(zone, ical_tz.VTimezoneInfo)
    summer, winter = dt.datetime(2026, 7, 10, 9, tzinfo=zone), dt.datetime(2026, 1, 10, 9, tzinfo=zone)
    assert summer.utcoffset() == dt.timedelta(hours=2) and winter.utcoffset() == dt.timedelta(hours=1)
    assert summer.dst() == dt.timedelta(hours=1) and winter.dst() == dt.timedelta(0)
    assert summer.tzname() == "Kiboto Test Zone"
    # the change itself: the last Sunday of March 2026 is the 29th
    assert dt.datetime(2026, 3, 29, 1, 59, tzinfo=zone).utcoffset() == dt.timedelta(hours=1)
    assert dt.datetime(2026, 3, 29, 2, 0, tzinfo=zone).utcoffset() == dt.timedelta(hours=2)
    # before its first onset: TZOFFSETFROM of the earliest rule
    assert dt.datetime(1500, 6, 1, tzinfo=zone).utcoffset() == dt.timedelta(hours=1)
    # nothing usable in the block, or no block: the household's zone
    assert ical_tz.resolve("Kiboto Test Zone", {"Kiboto Test Zone": ical.Component("VTIMEZONE")}) == ZoneInfo(
        "Asia/Tokyo"
    )
    assert ical_tz.resolve("Kiboto Test Zone") == ZoneInfo("Asia/Tokyo")
    assert ical_tz.resolve("Europe/Berlin", {}) == ZoneInfo("Europe/Berlin")


def test_fixed_offset_block_without_rules():
    block = ical.parse(
        cal(
            "BEGIN:VCALENDAR",
            "BEGIN:VTIMEZONE",
            "TZID:Fixed",
            "BEGIN:STANDARD",
            "DTSTART:19700101T000000",
            "TZOFFSETFROM:+0530",
            "TZOFFSETTO:+0530",
            "TZNAME:IST",
            "END:STANDARD",
            "BEGIN:STANDARD",
            "DTSTART:bad",
            "TZOFFSETFROM:+99",
            "TZOFFSETTO:+0100",
            "END:STANDARD",
            "END:VTIMEZONE",
            "END:VCALENDAR",
        )
    ).subs("VTIMEZONE")[0]
    zone = ical_tz.VTimezoneInfo(block)
    assert dt.datetime(2026, 1, 1, tzinfo=zone).utcoffset() == dt.timedelta(hours=5, minutes=30)
    assert dt.datetime(2026, 1, 1, tzinfo=zone).tzname() == "IST"
    assert zone.utcoffset(None) == dt.timedelta(hours=5, minutes=30)


def test_values_of_dates_and_times(monkeypatch):
    monkeypatch.setattr("backend.services.identity.get_identity", lambda: {"timezone": "Europe/Berlin"})
    vals, zone = ical_tz.parse_value(ical.parse_line("DTSTART;VALUE=DATE:20260301"))
    assert vals == [dt.date(2026, 3, 1)]
    vals, zone = ical_tz.parse_value(ical.parse_line("DTSTART:20260301T120000Z"))
    assert vals == [dt.datetime(2026, 3, 1, 12)] and zone == dt.UTC
    vals, zone = ical_tz.parse_value(ical.parse_line("EXDATE;TZID=America/New_York:20260301T120000Z,20260302T0800"))
    assert vals == [dt.datetime(2026, 3, 1, 7), dt.datetime(2026, 3, 2, 8)] and zone == ZoneInfo("America/New_York")
    vals, zone = ical_tz.parse_value(ical.parse_line("RDATE;VALUE=PERIOD:20260301T100000/PT1H,junk,20261341"))
    assert vals == [dt.datetime(2026, 3, 1, 10)] and zone == ZoneInfo("Europe/Berlin")
    assert ical_tz.floating(ical.parse_line("DTSTART:20260301T100000"))
    assert not ical_tz.floating(ical.parse_line("DTSTART:20260301T100000Z"))


def test_vtimezone_for_the_household_zone():
    comp = ical_tz.vtimezone("Europe/Berlin", 2026, 2026)
    assert comp.value("TZID") == "Europe/Berlin"
    onsets = [(c.name, c.value("DTSTART"), c.value("TZOFFSETFROM"), c.value("TZOFFSETTO")) for c in comp.children]
    assert onsets == [
        ("STANDARD", "20260101T010000", "+0100", "+0100"),
        ("DAYLIGHT", "20260329T020000", "+0100", "+0200"),
        ("STANDARD", "20261025T030000", "+0200", "+0100"),
    ]
    # read back, the block places times as the zone database does
    zone = ical_tz.VTimezoneInfo(comp)
    for month in (2, 5, 11):
        when = dt.datetime(2026, month, 3, 9)
        assert when.replace(tzinfo=zone).utcoffset() == when.replace(tzinfo=ZoneInfo("Europe/Berlin")).utcoffset()
    utc = ical_tz.vtimezone("Nowhere/Land", 1900, 1900)
    assert utc.value("TZID") == "UTC" and len(utc.children) == 1
    assert utc.children[0].value("TZOFFSETTO") == "+0000"
    kolkata = ical_tz.vtimezone("Asia/Kolkata", 2026, 2100)
    assert kolkata.children[0].value("TZOFFSETTO") == "+0530"
    assert len(ical_tz.vtimezone("America/New_York", 2000, 2100).children) == 1 + 2 * 30  # at most 30 years


# --- repeats ------------------------------------------------------------------------------------

YEAR = (dt.datetime(2026, 1, 1), dt.datetime(2027, 1, 1))


def days(start, rule, window=YEAR, **kw):
    return [
        s.isoformat() if isinstance(s, dt.date) and not isinstance(s, dt.datetime) else s.strftime("%Y-%m-%d %H:%M")
        for s in ical_rrule.expand(start, rule, window, **kw).starts
    ]


NINE = dt.datetime(2026, 1, 1, 9)


@pytest.mark.parametrize(
    "start,rule,expected",
    [
        (NINE, "FREQ=DAILY;COUNT=3", ["2026-01-01 09:00", "2026-01-02 09:00", "2026-01-03 09:00"]),
        (NINE, "FREQ=DAILY;INTERVAL=10;COUNT=3", ["2026-01-01 09:00", "2026-01-11 09:00", "2026-01-21 09:00"]),
        (NINE, "FREQ=DAILY;BYDAY=SA,SU;COUNT=3", ["2026-01-01 09:00", "2026-01-03 09:00", "2026-01-04 09:00"]),
        (NINE, "FREQ=DAILY;BYMONTH=2;BYMONTHDAY=-1;COUNT=2", ["2026-01-01 09:00", "2026-02-28 09:00"]),
        (
            dt.datetime(2026, 1, 5, 18),
            "FREQ=WEEKLY;INTERVAL=2;BYDAY=MO,WE;COUNT=5",
            ["2026-01-05 18:00", "2026-01-07 18:00", "2026-01-19 18:00", "2026-01-21 18:00", "2026-02-02 18:00"],
        ),
        # WKST=SU moves which Sunday belongs to the week (RFC 5545 §3.3.10 example)
        (
            dt.datetime(2026, 8, 4, 9),
            "FREQ=WEEKLY;INTERVAL=2;COUNT=4;BYDAY=TU,SU;WKST=MO",
            ["2026-08-04 09:00", "2026-08-09 09:00", "2026-08-18 09:00", "2026-08-23 09:00"],
        ),
        (
            dt.datetime(2026, 8, 4, 9),
            "FREQ=WEEKLY;INTERVAL=2;COUNT=4;BYDAY=TU,SU;WKST=SU",
            ["2026-08-04 09:00", "2026-08-16 09:00", "2026-08-18 09:00", "2026-08-30 09:00"],
        ),
        (
            dt.datetime(2026, 1, 12, 19),
            "FREQ=MONTHLY;BYDAY=2MO;UNTIL=20260501T000000Z",
            ["2026-01-12 19:00", "2026-02-09 19:00", "2026-03-09 19:00", "2026-04-13 19:00"],
        ),
        (
            dt.datetime(2026, 1, 30, 17),
            "FREQ=MONTHLY;BYDAY=-1FR;COUNT=3",
            ["2026-01-30 17:00", "2026-02-27 17:00", "2026-03-27 17:00"],
        ),
        # the last weekday of the month
        (
            dt.datetime(2026, 1, 30, 9),
            "FREQ=MONTHLY;BYDAY=MO,TU,WE,TH,FR;BYSETPOS=-1;COUNT=6",
            [
                "2026-01-30 09:00",
                "2026-02-27 09:00",
                "2026-03-31 09:00",
                "2026-04-30 09:00",
                "2026-05-29 09:00",
                "2026-06-30 09:00",
            ],
        ),
        (
            dt.datetime(2026, 1, 31, 9),
            "FREQ=MONTHLY;COUNT=4",
            ["2026-01-31 09:00", "2026-03-31 09:00", "2026-05-31 09:00", "2026-07-31 09:00"],
        ),
        (
            dt.datetime(2026, 1, 31, 9),
            "FREQ=MONTHLY;BYMONTHDAY=-1;COUNT=3",
            ["2026-01-31 09:00", "2026-02-28 09:00", "2026-03-31 09:00"],
        ),
        (
            dt.datetime(2026, 1, 1, 9),
            "FREQ=MONTHLY;BYMONTH=1,7;BYMONTHDAY=1,15;COUNT=4",
            ["2026-01-01 09:00", "2026-01-15 09:00", "2026-07-01 09:00", "2026-07-15 09:00"],
        ),
        (
            dt.datetime(2026, 1, 13, 9),
            "FREQ=MONTHLY;BYDAY=FR;BYMONTHDAY=13;COUNT=2",
            ["2026-01-13 09:00", "2026-02-13 09:00"],
        ),
        (NINE, "FREQ=YEARLY;BYDAY=20MO", ["2026-01-01 09:00", "2026-05-18 09:00"]),
        (NINE, "FREQ=YEARLY;BYMONTH=3,6;COUNT=3", ["2026-01-01 09:00", "2026-03-01 09:00", "2026-06-01 09:00"]),
        (NINE, "FREQ=YEARLY;BYMONTHDAY=15;COUNT=3", ["2026-01-01 09:00", "2026-01-15 09:00", "2026-02-15 09:00"]),
        (
            dt.datetime(2026, 11, 26, 12),
            "FREQ=YEARLY;BYMONTH=11;BYDAY=4TH",
            ["2026-11-26 12:00"],
        ),
    ],
)
def test_rule_table(start, rule, expected):
    assert days(start, rule) == expected


def test_us_election_day_over_years():
    # RFC 5545: every 4 years, the first Tuesday after a Monday in November
    rule = "FREQ=YEARLY;INTERVAL=4;BYMONTH=11;BYDAY=TU;BYMONTHDAY=2,3,4,5,6,7,8"
    window = (dt.datetime(1996, 1, 1), dt.datetime(2009, 1, 1))
    assert days(dt.datetime(1996, 11, 5, 9), rule, window) == [
        "1996-11-05 09:00",
        "2000-11-07 09:00",
        "2004-11-02 09:00",
        "2008-11-04 09:00",
    ]


def test_feb_29_every_year_shows_only_in_leap_years():
    window = (dt.datetime(2024, 1, 1), dt.datetime(2033, 1, 1))
    assert days(dt.date(2024, 2, 29), "FREQ=YEARLY", window) == ["2024-02-29", "2028-02-29", "2032-02-29"]


def test_until_date_count_exdate_rdate():
    assert days(dt.date(2026, 3, 1), "FREQ=DAILY;UNTIL=20260303") == ["2026-03-01", "2026-03-02", "2026-03-03"]
    assert days(dt.datetime(2026, 3, 1, 9), "FREQ=DAILY;UNTIL=20260302") == ["2026-03-01 09:00", "2026-03-02 09:00"]
    # an EXDATE still counts toward COUNT; an RDATE comes on top
    got = days(
        dt.date(2026, 3, 1),
        "FREQ=WEEKLY;COUNT=3",
        exdates=[dt.date(2026, 3, 8)],
        rdates=[dt.date(2026, 3, 10), dt.date(2030, 1, 1)],
    )
    assert got == ["2026-03-01", "2026-03-10", "2026-03-15"]
    timed = days(
        dt.datetime(2026, 3, 1, 9),
        "FREQ=DAILY;COUNT=4",
        exdates=[dt.datetime(2026, 3, 2, 9), dt.date(2026, 3, 3)],
    )
    assert timed == ["2026-03-01 09:00", "2026-03-04 09:00"]
    # an RDATE without a rule
    assert days(dt.date(2026, 3, 1), None, rdates=[dt.date(2026, 4, 1)]) == ["2026-03-01", "2026-04-01"]
    # UNTIL in UTC is moved into the event's zone before comparing wall-clock times
    ny = ZoneInfo("America/New_York")
    got = days(dt.datetime(2026, 3, 2, 20), "FREQ=DAILY;UNTIL=20260304T010000Z", zone=ny)
    assert got == ["2026-03-02 20:00", "2026-03-03 20:00"]
    # an explicit until wins over the rule's
    assert days(dt.date(2026, 3, 1), "FREQ=DAILY;UNTIL=20261231", until=dt.date(2026, 3, 2)) == [
        "2026-03-01",
        "2026-03-02",
    ]


def test_only_starts_in_the_window_and_a_far_start_jumps_ahead():
    window = (dt.datetime(2026, 6, 1), dt.datetime(2026, 6, 4))
    assert days(dt.datetime(1990, 1, 1, 7), "FREQ=DAILY", window) == [
        "2026-06-01 07:00",
        "2026-06-02 07:00",
        "2026-06-03 07:00",
    ]
    assert days(
        dt.datetime(1990, 1, 1, 7), "FREQ=WEEKLY;INTERVAL=3", (dt.datetime(2026, 6, 1), dt.datetime(2026, 7, 1))
    )
    assert days(dt.datetime(1990, 1, 15, 7), "FREQ=MONTHLY", window) == []
    assert days(dt.datetime(1990, 6, 2, 7), "FREQ=YEARLY", window) == ["2026-06-02 07:00"]
    assert days(dt.datetime(2026, 7, 1, 9), "FREQ=DAILY", window) == []  # starts after the window


def test_daylight_saving_keeps_the_wall_clock():
    berlin, ny = ZoneInfo("Europe/Berlin"), ZoneInfo("America/New_York")
    starts = ical_rrule.expand(dt.datetime(2026, 3, 22, 9), "FREQ=WEEKLY;COUNT=3", YEAR).starts
    utc = [s.replace(tzinfo=berlin).astimezone(dt.UTC).hour for s in starts]
    assert [s.hour for s in starts] == [9, 9, 9] and utc == [8, 7, 7]  # Berlin moved on 29 March
    starts = ical_rrule.expand(dt.datetime(2026, 10, 26, 9), "FREQ=WEEKLY;COUNT=2", YEAR).starts
    assert [s.replace(tzinfo=ny).astimezone(dt.UTC).hour for s in starts] == [13, 14]  # New York on 1 Nov


def test_caps():
    huge = ical_rrule.expand(NINE, "FREQ=DAILY;COUNT=1000000000", (dt.datetime(2026, 1, 1), dt.datetime(9999, 1, 1)))
    assert len(huge.starts) == ical_rrule.MAX_INSTANCES and huge.truncated
    assert ical_rrule.parse_rule("FREQ=DAILY;COUNT=1000000000").count == ical_rrule.MAX_COUNT
    never = ical_rrule.expand(
        NINE, "FREQ=MONTHLY;BYMONTH=2;BYMONTHDAY=30", (dt.datetime(2026, 1, 1), dt.datetime(9999, 1, 1))
    )
    assert len(never.starts) == 1 and never.truncated  # stopped after MAX_STEPS empty months
    assert ical_rrule.parse_rule("FREQ=DAILY;INTERVAL=0").interval == 1
    far = ical_rrule.expand(
        dt.datetime(9990, 1, 1), "FREQ=YEARLY;INTERVAL=5", (dt.datetime(9990, 1, 1), dt.datetime(9999, 12, 31))
    )
    assert len(far.starts) == 2 and not far.truncated
    assert ical_rrule.expand(dt.datetime(9999, 12, 30), "FREQ=DAILY", (NINE, dt.datetime(9999, 12, 31, 23))).starts
    assert ical_rrule.expand(
        dt.datetime(9999, 11, 1), "FREQ=MONTHLY;BYMONTHDAY=1", (NINE, dt.datetime(9999, 12, 31, 23))
    ).starts


@pytest.mark.parametrize(
    "rule",
    [
        "FREQ=HOURLY",
        "FREQ=MINUTELY",
        "FREQ=SECONDLY",
        "FREQ=YEARLY;BYWEEKNO=20",
        "FREQ=YEARLY;BYYEARDAY=100",
        "FREQ=DAILY;BYHOUR=9,17",
        "FREQ=DAILY;BYDAY=XX",
        "FREQ=MONTHLY;BYMONTHDAY=0",
        "FREQ=MONTHLY;BYMONTHDAY=40",
        "FREQ=YEARLY;BYMONTH=13",
        "FREQ=MONTHLY;BYDAY=60MO",
        "FREQ=MONTHLY;BYDAY=+MO",
        "FREQ=WEEKLY;WKST=XX",
        "FREQ=DAILY;COUNT=x",
        "FREQ=DAILY;INTERVAL=-1",
        "FREQ=DAILY;;",
        "COUNT=3",
        "FREQ=MONTHLY;BYSETPOS=" + ",".join(["1"] * 500),
    ],
)
def test_unsupported_rules_show_the_first_start_only(rule):
    out = ical_rrule.expand(NINE, rule, YEAR)
    assert out.unsupported and [s.isoformat() for s in out.starts] == ["2026-01-01T09:00:00"]


def test_x_parts_are_ignored_and_bad_until_means_no_end():
    assert not ical_rrule.parse_rule("FREQ=DAILY;X-NAME=1").unsupported
    assert days(dt.date(2026, 12, 30), "FREQ=DAILY;UNTIL=soon") == ["2026-12-30", "2026-12-31"]
    with pytest.raises(ValueError):
        ical_rrule.parse_until("tomorrow")
    assert ical_rrule.parse_until("20260101T000000") == dt.datetime(2026, 1, 1)
