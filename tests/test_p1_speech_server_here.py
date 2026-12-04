"""P1: captions are made on the NAS, so the speech server must be on this machine
(ssrf_guard.on_this_machine): loopback, its own addresses, the host's when Kiboto runs in a
container, or an app on its container networks. Nothing here reads the machine itself."""

import ipaddress

import pytest

from backend.services import ssrf_guard

NAMES = {
    "kiboto-ovms": ["172.18.0.9"],
    "nas.local": ["192.168.1.10"],
    "gpu-box": ["192.168.1.77"],
    "split": ["172.18.0.9", "192.168.1.77"],
    "meta": ["169.254.169.254"],
}


@pytest.fixture(autouse=True)
def machine(monkeypatch):
    monkeypatch.setattr(
        ssrf_guard, "_resolve_host_ips", lambda name: [ipaddress.ip_address(a) for a in NAMES.get(name, [])]
    )
    monkeypatch.setattr(ssrf_guard, "own_addresses", lambda run=None: {"192.168.1.10", "fd00::10"})
    monkeypatch.setattr(ssrf_guard, "_host_addresses", lambda run=None: {"10.0.0.2"})
    monkeypatch.setattr(ssrf_guard, "container_networks", lambda: [ipaddress.ip_network("172.18.0.0/16")])


@pytest.mark.parametrize(
    "url",
    [
        "http://localhost:8000/v3",
        "http://speech.localhost/v1",
        "http://127.0.0.1:9000",
        "http://[::1]:9000",
        "http://[::ffff:127.0.0.1]:9000",
        "http://kiboto-ovms:8000/v3",
        "http://nas.local:8000",
        "http://192.168.1.10:8000",
        "http://[fd00::10]:8000",
        "https://10.0.0.2:8443",
        "http://172.18.3.4:8000",
    ],
)
def test_servers_on_this_machine_are_used(url):
    assert ssrf_guard.on_this_machine(url) == ""


@pytest.mark.parametrize(
    ("url", "said"),
    [
        ("http://gpu-box:8000/v1", "not on this machine"),
        ("http://192.168.1.77:8000", "not on this machine"),
        ("https://api.openai.com/v1", "could not be found"),
        ("http://split:8000", "not on this machine"),
        ("http://meta/", "reserved"),
        ("http://169.254.169.254/", "reserved"),
        ("http://0.0.0.0:8000", "reserved"),
        ("http://[fe80::1]:8000", "reserved"),
        ("ftp://localhost/", "http(s)"),
        ("not a url", "http(s)"),
        ("", "http(s)"),
        ("http://[::1/", "not a web address"),
    ],
)
def test_anything_else_is_refused_with_a_reason(url, said):
    assert said in ssrf_guard.on_this_machine(url)


def test_the_check_is_the_opposite_of_this_machine():
    assert ssrf_guard.this_machine("kiboto-ovms") and ssrf_guard.on_this_machine("http://kiboto-ovms") == ""
    assert not ssrf_guard.this_machine("gpu-box") and ssrf_guard.on_this_machine("http://gpu-box")
