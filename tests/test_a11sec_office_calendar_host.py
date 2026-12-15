"""A11-SEC-7: the office suite's family-calendar link is read at home only when its host is this NAS,
from the address checked (never the name again), and the read follows no redirect. Before, any host
name with the office suite's port and path counted, so a person could make Kiboto read any machine
at home every 6 hours, or a server on the internet could redirect the read into the home network."""

import http.client

import pytest

from backend.services import calendar_feeds, family_dav, safe_fetch, ssrf_guard

PATH = "/remote.php/dav/public-calendars/AbCdEf12GhIj?export"


@pytest.fixture(autouse=True)
def office(monkeypatch):
    monkeypatch.setattr(family_dav, "office_container", lambda: {"name": "office-suite", "running": True, "port": 8093})
    monkeypatch.setattr(family_dav, "own_ips", lambda: {"192.0.2.5", "2001:db8::5"})


def test_only_this_nas_is_read_at_home(monkeypatch):
    names = {"nas.home": ["192.0.2.5"], "router.home": ["192.0.2.1"], "both.home": ["192.0.2.5", "192.0.2.1"]}
    monkeypatch.setattr(
        ssrf_guard,
        "_resolve_host_ips",
        lambda n: [__import__("ipaddress").ip_address(a) for a in names.get(n, [])],
    )
    assert family_dav.family_calendar_url(f"webcal://192.0.2.5:8093{PATH}") == f"http://192.0.2.5:8093{PATH}"
    # a name of this NAS is read from the address checked, so it cannot change before the read
    assert family_dav.family_calendar_url(f"webcal://nas.home:8093{PATH}") == f"http://192.0.2.5:8093{PATH}"
    assert family_dav.family_calendar_url(f"http://[2001:db8::5]:8093{PATH}") == f"http://[2001:db8::5]:8093{PATH}"
    for other in (
        f"webcal://192.0.2.1:8093{PATH}",  # the router: another machine at home
        f"webcal://router.home:8093{PATH}",
        f"webcal://both.home:8093{PATH}",  # one of its addresses is not this NAS
        f"webcal://nowhere.example:8093{PATH}",  # does not resolve
        f"webcal://198.51.100.7:8093{PATH}",  # a server on the internet
    ):
        assert family_dav.family_calendar_url(other) is None, other


def test_another_host_is_a_plain_public_feed(monkeypatch):
    target, context, _why = calendar_feeds.feed_target(f"webcal://192.0.2.1:8093{PATH}")
    assert context == "public"  # the home network's own guard decides, as for any feed


class _Redirect:
    status = 302

    def getheader(self, name, default=None):
        return "http://192.0.2.1:80/admin" if name == "Location" else default

    def getheaders(self):
        return [("Location", "http://192.0.2.1:80/admin")]

    def read(self, n=-1):
        return b""

    def close(self):
        pass


class _Conn:
    opened: list = []

    def __init__(self, host, port, ip, timeout):
        self.host = host
        _Conn.opened.append((host, port))

    def request(self, *a, **kw):
        pass

    def getresponse(self):
        return _Redirect()

    def close(self):
        pass


def test_the_home_read_follows_no_redirect(monkeypatch):
    _Conn.opened = []
    monkeypatch.setattr(safe_fetch, "resolve_checked", lambda host, port, context: (host, 2))
    monkeypatch.setattr(safe_fetch, "_PinnedHTTPConnection", _Conn)
    with pytest.raises(ValueError, match="HTTP 302"):
        calendar_feeds.fetch_text(f"http://192.0.2.5:8093{PATH}", "lan")
    assert _Conn.opened == [("192.0.2.5", 8093)]  # the redirect's target was never opened
    # a public feed still follows redirects (each hop checked again)
    _Conn.opened = []
    with pytest.raises((safe_fetch.UnsafeURLError, ValueError, http.client.HTTPException)):
        calendar_feeds.fetch_text("http://cal.example.org/a.ics", "public")
    assert len(_Conn.opened) > 1
