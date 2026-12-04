"""Dynamic DNS publishes the NAS's own IPv6 address (AAAA) only while Kiboto's firewall is on (4 Dec):
without it that address reaches the machine itself from the whole internet, so only IPv4 goes out,
the page says why, and turning the firewall off takes the AAAA record away at the next update."""

import json
from pathlib import Path

import pytest

from backend.services import ddns, firewall

IP6 = "2a01:4f8::1"


class FakeHttp:
    def __init__(self, routes):
        self.routes = routes
        self.calls = []

    def __call__(self, method, url, headers, body):
        self.calls.append((method, url))
        for (m, part), answer in self.routes.items():
            if m == method and part in url:
                return answer
        return 404, "{}"


@pytest.fixture(autouse=True)
def _machine(tmp_path, monkeypatch):
    monkeypatch.setattr(ddns, "STATE_FILE", str(tmp_path / "ddns.json"))
    monkeypatch.setattr(ddns, "own_ipv6", lambda: IP6)
    monkeypatch.setattr("backend.runtime.native", lambda: True)
    fw = {"on": False, "can": True}
    monkeypatch.setattr(firewall, "state", lambda: {"enabled": fw["on"], "outside": {}})
    monkeypatch.setattr(firewall, "capability", lambda: (fw["can"], "" if fw["can"] else "no_nft"))
    return fw


def _cloudflare_http():
    ok = json.dumps({"success": True, "result": []})
    return FakeHttp(
        {
            ("GET", "cdn-cgi/trace"): (200, "ip=203.0.113.7\n"),
            ("GET", "/zones?"): (200, json.dumps({"success": True, "result": [{"id": "z1", "name": "example.com"}]})),
            ("GET", "type=AAAA"): (200, json.dumps({"success": True, "result": [{"id": "r6"}]})),
            ("GET", "type=A"): (200, ok),
            ("POST", "dns_records"): (200, ok),
            ("DELETE", "dns_records/r6"): (200, ok),
        }
    )


def test_firewall_on_needs_it_switched_on_and_in_force(_machine):
    assert ddns.firewall_on() is False
    _machine["on"] = True
    assert ddns.firewall_on() is True
    _machine["can"] = False  # switched on, but Kiboto can't load it here
    assert ddns.firewall_on() is False


def test_with_the_firewall_off_duckdns_gets_ipv4_only_and_the_page_says_why(_machine):
    ddns.save(True, "duckdns", "home", "tok")
    http = FakeHttp({("GET", "duckdns.org/update"): (200, "OK\n203.0.113.7\n\nUPDATED")})
    st = ddns.run_once(http=http)
    assert "ipv6=" not in http.calls[0][1] and st["last_ip6"] == "" and st["last_error"] == ""
    assert st["ipv6_held"] is True and ddns.public_state()["ipv6_held"] is True
    _machine["on"] = True
    st = ddns.run_once(http=http)
    assert "ipv6=2a01%3A4f8%3A%3A1" in http.calls[-1][1] and st["last_ip6"] == IP6
    assert st["ipv6_held"] is False


def test_turning_the_firewall_off_clears_the_duckdns_record_at_the_next_update(_machine):
    _machine["on"] = True
    ddns.save(True, "duckdns", "home", "tok")
    http = FakeHttp({("GET", "duckdns.org/update"): (200, "OK\n203.0.113.7\n2a01:4f8::1\nUPDATED")})
    ddns.run_once(http=http)
    _machine["on"] = False
    http.calls.clear()
    st = ddns.run_once(http=http)
    assert "clear=true" in http.calls[0][1] and "ipv6=" not in http.calls[1][1]
    assert st["last_ip6"] == "" and st["last_error"] == ""
    http.calls.clear()
    ddns.run_once(http=http)  # cleared once: the next updates are IPv4 only
    assert len(http.calls) == 1 and "clear=" not in http.calls[0][1]


def test_a_refused_duckdns_clear_is_said(_machine):
    ddns.save(True, "duckdns", "home", "tok")
    state = Path(ddns.STATE_FILE)
    st = json.loads(state.read_text())
    st["last_ip6"] = IP6
    state.write_text(json.dumps(st))
    st = ddns.run_once(http=FakeHttp({("GET", "clear=true"): (200, "KO")}))
    assert "DuckDNS refused" in st["last_error"] and json.loads(state.read_text())["last_ip6"] == IP6


def test_turning_the_firewall_off_deletes_the_cloudflare_aaaa_record(_machine):
    ddns.save(True, "cloudflare", "nas.example.com", "cf-token")
    state = Path(ddns.STATE_FILE)
    st = json.loads(state.read_text())
    st.update({"last_ip": "203.0.113.7", "last_ip6": IP6})
    state.write_text(json.dumps(st))
    http = _cloudflare_http()
    st = ddns.run_once(http=http)
    assert ("DELETE", "https://api.cloudflare.com/client/v4/zones/z1/dns_records/r6") in http.calls
    posted = [u for m, u in http.calls if m == "POST"]
    assert len(posted) == 1  # the A record only
    assert st["last_ip6"] == "" and st["last_error"] == ""


def test_without_an_ipv6_address_nothing_is_held(_machine, monkeypatch):
    monkeypatch.setattr(ddns, "own_ipv6", lambda: "")
    assert ddns.public_state()["ipv6_held"] is False
    monkeypatch.setattr("backend.runtime.native", lambda: False)  # a container: never its own address
    monkeypatch.setattr(ddns, "own_ipv6", lambda: IP6)
    assert ddns.public_state()["ipv6_held"] is False


def test_the_route_shows_why_ipv6_is_held(client, auth_headers):
    r = client.get("/api/network/ddns", headers=auth_headers)
    assert r.status_code == 200 and r.json()["ipv6_held"] is True
