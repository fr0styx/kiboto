"""calfix-a: Calendar's subscribed links are read again every 6 hours by the scheduler, one at a
time; a link that can't be read keeps its last good events; nothing on the internet is fetched
while the NAS has no way out; Jobs' Coming up lists the refresh. Every reading here goes through a
fake fetcher: no test touches the network."""

import datetime as dt
import ipaddress
from unittest.mock import patch

import pytest

from backend.services import calendar_feeds, calendar_store, ical_items, jobs_schedule, scheduler, ssrf_guard

NOW = 1_800_000_000.0
SIX_H = 6 * 3600
ICS = (
    "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//Test//EN\r\n"
    "BEGIN:VEVENT\r\nUID:t@x\r\nSUMMARY:{title}\r\nDTSTART:20270115T150000Z\r\nEND:VEVENT\r\n"
    "END:VCALENDAR\r\n"
)


@pytest.fixture(autouse=True)
def outside(monkeypatch):
    """Every outside address is public and nothing is looked up for real."""
    monkeypatch.setattr(calendar_feeds, "validate_public_url", lambda url: (True, ""))
    monkeypatch.setattr("backend.services.identity.get_identity", lambda: {"timezone": "UTC"})
    monkeypatch.setattr("backend.users_db.list_users", lambda: [{"id": "u1"}])  # the links' owner has an account
    real = ical_items.feed_items
    # the feed's window is counted from a fixed day, not the clock
    monkeypatch.setattr(
        ical_items, "feed_items", lambda *a, **k: real(*a, **k, now=dt.datetime(2027, 1, 1, tzinfo=dt.UTC))
    )


class Fetcher:
    """Answers each address with a calendar, or raises for the addresses in `broken`."""

    def __init__(self, broken=()):
        self.calls: list[tuple[str, str]] = []
        self.broken = set(broken)

    def __call__(self, url, where):
        self.calls.append((url, where))
        if url in self.broken:
            raise OSError("connection refused")
        return ICS.format(title=url.rsplit("/", 1)[-1])


def feed(fid, url, **more):
    return {"id": fid, "name": fid.title(), "url": url, "enabled": True, "owner": "u1", **more}


def save(*feeds, events=()):
    calendar_store.transact(lambda s: s.update(feeds=list(feeds), feed_events=list(events)))


def stored():
    return calendar_store.load()


def titles(store, fid):
    return [ev["title"] for ev in store["feed_events"] if ev["feed_id"] == fid]


def read_now(fetch, now=NOW, up=True):
    return calendar_feeds.refresh_due(now, fetch=fetch, is_online=lambda: up)


def test_due_links_are_read_one_at_a_time_and_others_wait(monkeypatch):
    save(
        feed("school", "https://cal.example.org/school", last_tried=NOW - SIX_H),
        feed("club", "https://cal.example.org/club", last_synced=NOW - SIX_H - 60),
        feed("fresh", "https://cal.example.org/fresh", last_tried=NOW - SIX_H + 60),
        feed("off", "https://cal.example.org/off", enabled=False),
        feed("blank", "  "),
    )
    fetch = Fetcher()
    assert read_now(fetch) == 2
    assert fetch.calls == [("https://cal.example.org/school", "public"), ("https://cal.example.org/club", "public")]
    store = stored()
    assert titles(store, "school") == ["school"] and titles(store, "club") == ["club"]
    by_id = {f["id"]: f for f in store["feeds"]}
    assert by_id["school"]["last_tried"] == NOW and by_id["school"]["last_synced"] == NOW
    assert by_id["school"]["event_count"] == 1 and by_id["school"]["error"] is None
    assert "last_tried" not in by_id["off"] and by_id["fresh"]["last_tried"] == NOW - SIX_H + 60


def test_a_link_is_never_read_more_often_than_every_6_hours():
    save(feed("school", "https://cal.example.org/school"))
    fetch = Fetcher()
    assert read_now(fetch) == 1
    for later in (60, 3600, SIX_H - 1):
        assert read_now(fetch, NOW + later) == 0
    assert read_now(fetch, NOW + SIX_H) == 1
    assert len(fetch.calls) == 2


def test_a_link_that_fails_keeps_its_last_good_events_and_says_when_it_last_worked():
    url = "https://cal.example.org/school"
    good = {"id": "old", "feed_id": "school", "title": "Term starts", "date": "2027-01-10"}
    save(feed("school", url, last_synced=NOW - 7 * 3600, event_count=1), events=[good])
    fetch = Fetcher(broken={url})
    assert read_now(fetch) == 1
    store = stored()
    (school,) = store["feeds"]
    assert titles(store, "school") == ["Term starts"]
    assert school["last_synced"] == NOW - 7 * 3600 and school["event_count"] == 1
    assert school["last_tried"] == NOW and school["error"].startswith("Failed fetching calendar")
    assert read_now(fetch, NOW + 60) == 0  # a broken link waits its 6 hours too


def test_no_way_out_reads_only_the_office_suites_calendar_and_marks_nothing():
    save(
        feed("school", "https://cal.example.org/school"),
        feed(
            "family", "webcal://192.0.2.5:8093/remote.php/dav/public-calendars/AbCdEf12GhIj?export", provider="family"
        ),
    )
    lan = "http://192.0.2.5:8093/remote.php/dav/public-calendars/AbCdEf12GhIj?export"
    fetch = Fetcher()
    with patch.object(calendar_feeds.family_dav, "family_calendar_url", lambda u: lan if "8093" in u else None):
        assert read_now(fetch, up=False) == 1
    assert fetch.calls == [(lan, "lan")]
    school = next(f for f in stored()["feeds"] if f["id"] == "school")
    assert "last_tried" not in school  # tried again at the next look
    assert read_now(Fetcher(), up=False) == 0
    assert read_now(Fetcher(), up=True) == 1


def test_a_link_removed_or_moved_while_it_was_read_is_left_alone():
    url = "https://cal.example.org/school"
    save(feed("school", url))
    reading = dict(feed("school", url), last_tried=NOW, last_synced=NOW, event_count=1, error=None)
    events = [{"feed_id": "school", "title": "x"}]
    store = stored()
    store["feeds"][0]["url"] = "https://cal.example.org/other"
    assert calendar_feeds.keep(store, reading, events) is False and store["feed_events"] == []
    store["feeds"] = []
    assert calendar_feeds.keep(store, reading, events) is False
    store = stored()
    assert calendar_feeds.keep(store, reading, events) is True and titles(store, "school") == ["x"]


def test_a_blocked_address_is_not_fetched(monkeypatch):
    """The internet's rules stay: a private or loopback address never reaches the fetcher."""
    monkeypatch.undo()
    monkeypatch.setattr(ssrf_guard, "_resolve_host_ips", lambda host: [ipaddress.ip_address("192.0.2.1")])
    monkeypatch.setattr(ssrf_guard, "is_loopback_or_metadata", lambda ip: False)
    fetch = Fetcher()
    for url in ("http://127.0.0.1/cal.ics", "ftp://cal.example.org/cal.ics", "  "):
        item = feed("x", url)
        assert calendar_feeds.read(item, NOW, fetch) is None and item["last_tried"] == NOW
        assert item["error"] in ("Empty URL",) or item["error"].startswith("Security blocked")
    monkeypatch.setattr(ssrf_guard, "_resolve_host_ips", lambda host: [ipaddress.ip_address("10.0.0.7")])
    item = feed("y", "https://cal.example.org/cal.ics")
    assert calendar_feeds.read(item, NOW, fetch) is None and "Private network" in item["error"]
    assert fetch.calls == []


def test_the_reading_keeps_its_size_and_time_limits(monkeypatch):
    seen = {}

    def fake(url, context="public", **kw):
        seen.update(kw, url=url, context=context)
        return 200, {"content-type": "text/calendar; charset=utf-8"}, b"BEGIN:VCALENDAR\r\nEND:VCALENDAR\r\n"

    monkeypatch.setattr("backend.services.safe_fetch.safe_fetch", fake)
    assert calendar_feeds.fetch_text("https://cal.example.org/a.ics", "public").startswith("BEGIN:VCALENDAR")
    assert seen["max_bytes"] == 10 * 1024 * 1024 and seen["timeout"] == 12 and seen["context"] == "public"
    monkeypatch.setattr("backend.services.safe_fetch.safe_fetch", lambda url, **kw: (404, {}, b""))
    with pytest.raises(ValueError, match="HTTP 404"):
        calendar_feeds.fetch_text("https://cal.example.org/a.ics", "public")


def test_the_route_tables_say_whether_there_is_a_way_out(monkeypatch, tmp_path):
    v4, v6 = tmp_path / "route", tmp_path / "ipv6_route"
    head = "Iface\tDestination\tGateway\tFlags\tRefCnt\tUse\tMetric\tMask\n"
    paths = {"route": str(v4), "ipv6_route": str(v6)}
    monkeypatch.setattr(calendar_feeds, "_route_table", lambda name: paths.get(name))
    v4.write_text(head + "eth0\t0002000A\t00000000\t0001\t0\t0\t0\t00FFFFFF\n")
    v6.write_text("")
    assert calendar_feeds.online() is False  # only the home network
    v4.write_text(head + "eth0\t00000000\t0102000A\t0003\t0\t0\t0\t00000000\n")
    assert calendar_feeds.online() is True
    v4.write_text(head)
    v6.write_text(
        f"{'0' * 32} 00 {'0' * 32} 00 fe800000000000000000000000000001 00000400 00000001 00000000 00000003 eth0\n"
    )
    assert calendar_feeds.online() is True
    v6.write_text(f"{'0' * 32} 00 {'0' * 32} 00 {'0' * 32} ffffffff 00000001 00000000 00200200 lo\n")
    assert calendar_feeds.online() is False
    v4.write_text(head + "eth0\t00000000\t0102000A\tzz\t0\t0\t0\t00000000\n")
    assert calendar_feeds.online() is True  # a table that can't be read: the reading itself will tell
    paths.clear()
    assert calendar_feeds.online() is True  # no tables to read (not Linux)


def test_the_route_table_is_the_hosts_own_first(monkeypatch, tmp_path):
    from backend import config

    monkeypatch.setattr(config, "HOST_PROC", str(tmp_path))
    (tmp_path / "net").mkdir()
    (tmp_path / "net" / "route").write_text("")
    assert calendar_feeds._route_table("route") == str(tmp_path / "net" / "route")
    (tmp_path / "1" / "net").mkdir(parents=True)
    (tmp_path / "1" / "net" / "route").write_text("")
    assert calendar_feeds._route_table("route") == str(tmp_path / "1" / "net" / "route")


def test_the_scheduler_looks_every_15_minutes_in_a_thread_of_its_own(monkeypatch):
    started = []
    monkeypatch.setattr(scheduler, "on_its_own", lambda name, fn, *args: started.append((name, fn, args)) or True)
    for at in (NOW, NOW + 60, NOW + 899, NOW + 900):
        scheduler._maybe_refresh_calendar_links(at)
    assert [(n, a) for n, _fn, a in started] == [("calendar links", (NOW,)), ("calendar links", (NOW + 900,))]
    ran = []
    monkeypatch.setattr(calendar_feeds, "refresh_due", lambda now: ran.append(now))
    started[0][1](NOW)
    assert ran == [NOW]

    def broken(now):
        raise OSError("disk")

    monkeypatch.setattr(calendar_feeds, "refresh_due", broken)
    scheduler._run_calendar_links(NOW)  # said in the log, the scheduler goes on


def test_coming_up_lists_the_refresh_with_how_many_links_not_whose():
    assert jobs_schedule._calendar_links(NOW) == []
    save(
        feed("school", "https://cal.example.org/school", last_tried=NOW - 3600),
        feed("club", "https://cal.example.org/club", last_tried=NOW - 2 * 3600),
        feed("off", "https://cal.example.org/off", enabled=False),
    )
    (row,) = jobs_schedule._calendar_links(NOW)
    assert row["id"] == "calendar:links" and row["every"] == "6h" and row["app"] == "calendar"
    assert row["at"] == NOW - 2 * 3600 + SIX_H and row["note_params"] == {"n": 2} and row["note"] == "Links: 2"
    assert "School" not in str(row) and "Club" not in str(row)
    save(feed("new", "https://cal.example.org/new"))
    assert jobs_schedule._calendar_links(NOW)[0]["at"] == NOW  # due now


def _client_fetch(monkeypatch, broken=False):
    def fake(url, context="public", **_kw):
        if broken:
            raise OSError("timed out")
        return 200, {"content-type": "text/calendar"}, ICS.format(title="Match").encode()

    monkeypatch.setattr("backend.services.safe_fetch.safe_fetch", fake)


def test_through_the_api_a_failed_reading_keeps_the_events(client, auth_headers, monkeypatch):
    url = "https://cal.example.org/club.ics"
    _client_fetch(monkeypatch)
    made = client.post("/api/calendar/feeds", json={"name": "Club", "url": url}, headers=auth_headers).json()["feed"]
    assert made["event_count"] == 1 and made["last_tried"] == made["last_synced"]
    _client_fetch(monkeypatch, broken=True)
    body = client.post("/api/calendar/sync", headers=auth_headers).json()
    assert body["total_events"] == 0 and body["feeds"][0]["error"].startswith("Failed fetching calendar")
    events = client.get("/api/calendar/events?start_date=2027-01-01&end_date=2027-01-31", headers=auth_headers)
    assert [e["title"] for e in events.json()["events"]] == ["Match"]
    (kept,) = client.get("/api/calendar/feeds", headers=auth_headers).json()["feeds"]
    assert kept["last_synced"] == made["last_synced"] and kept["event_count"] == 1 and kept["error"]
    # saved again with the same address (a new colour): its readings stay; another address: they go
    again = {"id": made["id"], "name": "Club", "url": url, "color": "#123456", "last_synced": 5, "event_count": 9}
    saved = client.post("/api/calendar/feeds", json=again, headers=auth_headers).json()["feed"]
    assert saved["last_synced"] == made["last_synced"] and saved["event_count"] == 1
    moved = dict(again, url="https://cal.example.org/other.ics")
    assert client.post("/api/calendar/feeds", json=moved, headers=auth_headers).json()["feed"]["last_synced"] is None
    events = client.get("/api/calendar/events?start_date=2027-01-01&end_date=2027-01-31", headers=auth_headers)
    assert events.json()["events"] == []
