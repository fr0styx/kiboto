"""On a machine installed from Kiboto's image, the networks its own ports are on at its first start
are home to the firewall too: a home network on 100.64.0.0/10 or a public range is not shut out of
SSH and the page. Containers', virtual machines' and VPNs' networks never count."""

import json
import os

import pytest

from backend.services import firewall, host_door


def _link(name, *addrs, scope="global"):
    return {
        "ifname": name,
        "addr_info": [
            {"family": "inet", "local": a.split("/")[0], "prefixlen": int(a.split("/")[1]), "scope": scope}
            for a in addrs
        ],
    }


LINKS = [
    _link("lo", "127.0.0.1/8", scope="host"),
    _link("enp1s0", "100.71.4.20/24"),  # the home network, on the shared-address range
    _link("enp2s0", "203.0.113.9/28"),  # a public range given by the provider
    _link("enp3s0", "192.168.1.5/24"),  # private: home anyway
    _link("docker0", "172.17.0.1/16"),
    _link("br-1a2b3c", "100.80.0.1/24"),  # a container network on an odd range: never home
    _link("virbr0", "100.81.0.1/24"),
    _link("tailscale0", "100.101.102.103/32"),
    _link("wg0", "198.51.100.1/24"),
    _link("enp4s0", "169.254.3.3/16", scope="link"),
    _link("enp5s0", "198.18.0.7/15"),  # wider than a /16: never a home's
]


class Ip:
    def __init__(self, links=LINKS, rc=0):
        self.links, self.rc, self.calls = links, rc, []

    def __call__(self, cmd, **kw):
        self.calls.append(cmd)
        return type("R", (), {"returncode": self.rc, "stdout": json.dumps(self.links)})()


@pytest.fixture
def image(tmp_path, monkeypatch):
    mark = tmp_path / "from-install-image"
    mark.write_text("")
    monkeypatch.setattr(firewall, "FROM_IMAGE", str(mark))
    monkeypatch.setattr(firewall, "HOME_FILE", str(tmp_path / "etc" / "home-networks"))
    monkeypatch.setattr(firewall, "STATE_FILE", str(tmp_path / "firewall.json"))
    monkeypatch.setattr(firewall, "IF_INET6", str(tmp_path / "no-if_inet6"))
    return tmp_path


def test_the_own_networks_are_the_ports_networks_not_containers_vms_or_vpns():
    ip = Ip()
    assert firewall.own_networks(ip) == ("100.71.4.0/24", "192.168.1.0/24", "198.18.0.0/15", "203.0.113.0/28")
    assert ip.calls == [["ip", "-j", "-4", "addr", "show"]]
    assert firewall.own_networks(Ip(rc=1)) is None
    assert firewall.own_networks(Ip(links=[LINKS[0], LINKS[4]])) is None  # no network of its own yet


def test_at_the_first_start_they_become_home_and_ssh_and_the_page_let_them_in(image):
    assert firewall.record_home_networks(Ip()) == ("100.71.4.0/24", "203.0.113.0/28")
    assert oct(os.stat(firewall.HOME_FILE).st_mode & 0o777) == "0o644"  # the web process reads it too
    v4, _v6 = firewall.home(onlink=())
    assert v4 == (*firewall.LAN4, "100.71.4.0/24", "203.0.113.0/28")
    assert firewall.is_home("100.71.4.77", onlink=()) and firewall.is_home("203.0.113.14", onlink=())
    assert not firewall.is_home("203.0.113.17", onlink=()) and not firewall.is_home("203.0.114.1", onlink=())
    rules = firewall.ruleset(firewall.state(), onlink=())  # on, nothing ticked: as the image starts
    assert "ip saddr { 10.0.0.0/8, 172.16.0.0/12, 192.168.0.0/16, 100.71.4.0/24, 203.0.113.0/28 } accept" in rules
    assert (
        "ct status dnat ip saddr != { 10.0.0.0/8, 172.16.0.0/12, 192.168.0.0/16, 100.71.4.0/24, 203.0.113.0/28 }"
        in rules
    )


def test_only_once_and_only_while_the_firewall_was_never_set(image):
    assert firewall.record_home_networks(Ip()) is not None
    ip = Ip(links=[_link("enp1s0", "100.99.0.2/24")])
    assert firewall.record_home_networks(ip) is None and ip.calls == []  # recorded before: kept as it is
    os.remove(firewall.HOME_FILE)
    with open(firewall.STATE_FILE, "w", encoding="utf-8") as f:
        f.write('{"enabled": true}')
    assert firewall.record_home_networks(ip) is None and not os.path.exists(firewall.HOME_FILE)  # set by the owner


def test_not_on_a_machine_set_up_by_hand(image):
    os.remove(firewall.FROM_IMAGE)
    assert firewall.record_home_networks(Ip()) is None and not os.path.exists(firewall.HOME_FILE)


def test_no_network_yet_is_tried_at_the_next_start_and_a_private_one_is_recorded_as_nothing(image):
    assert firewall.record_home_networks(Ip(rc=1)) is None and not os.path.exists(firewall.HOME_FILE)
    assert firewall.record_home_networks(Ip(links=[_link("enp1s0", "192.168.7.3/24")])) == ()
    assert os.path.exists(firewall.HOME_FILE) and firewall.recorded() == ()


def test_what_is_read_back_is_checked_again(image):
    os.makedirs(os.path.dirname(firewall.HOME_FILE))
    with open(firewall.HOME_FILE, "w", encoding="utf-8") as f:
        f.write(
            "# comment\n100.71.4.0/24\n0.0.0.0/0\n100.64.0.0/10\n10.1.0.0/16\nnonsense\n100.71.4.0/24\n100.71.4.9/24\n"
        )
    assert firewall.recorded() == ("100.71.4.0/24",)


def test_the_root_services_start_records_them_and_a_failure_still_loads_the_firewall(image, monkeypatch):
    calls = []
    monkeypatch.setattr(firewall, "record_home_networks", lambda: calls.append("record") or ("100.71.4.0/24",))
    monkeypatch.setattr(firewall, "capability", lambda: (True, ""))
    monkeypatch.setattr(firewall, "apply", lambda st, run=None: calls.append("apply"))
    monkeypatch.setattr(firewall, "keep_current", lambda run=None: True)
    assert host_door.firewall_at_start(sleep=lambda s: None) is True
    assert calls == ["record", "apply"]

    def fails():
        raise PermissionError("read-only /etc")

    calls.clear()
    monkeypatch.setattr(firewall, "record_home_networks", fails)
    assert host_door.firewall_at_start(sleep=lambda s: None) is True and calls == ["apply"]
