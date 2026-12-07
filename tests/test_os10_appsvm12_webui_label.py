"""OS10-APPSVM-12: an app's Unraid web page label is taken only when it points at this machine;
otherwise the published port is used, as for an app without the label."""

import pytest

from backend.hardware import docker_stats

PORTS = [{"PrivatePort": 8096, "PublicPort": 18096, "Type": "tcp", "IP": "0.0.0.0"}]


@pytest.mark.parametrize(
    ("label", "want"),
    [
        ("http://[IP]:[PORT:8096]/", "http://[HOST]:18096/"),
        ("https://[IP]:[PORT:8096]/web/index.html", "https://[HOST]:18096/web/index.html"),
        ("http://[HOST]:8080", "http://[HOST]:8080"),
        ("HTTP://[IP]/?a=1", "HTTP://[HOST]/?a=1"),
    ],
)
def test_a_label_on_this_machine_is_used(label, want):
    _ports, _primary, url = docker_stats._parse_ports_and_webui(PORTS, {"net.unraid.docker.webui": label})
    assert url == want


@pytest.mark.parametrize(
    "label",
    [
        "https://sign-in.example.net/kiboto",
        "javascript:alert(1)",
        "http://[IP]@198.51.100.7/",
        "http://[IP].example.net/",
        "//[IP]:[PORT:8096]/",
    ],
)
def test_any_other_label_falls_back_to_the_port(label):
    _ports, primary, url = docker_stats._parse_ports_and_webui(PORTS, {"net.unraid.docker.webui": label})
    assert url == "http://[HOST]:18096/" and primary == 18096
