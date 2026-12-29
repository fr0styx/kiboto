"""On a machine installed from Kiboto's image, the networks its own ports are on at its first start
are home to the firewall too: a home network on 100.64.0.0/10 is not shut out of SSH and the page.
Containers', virtual machines' and VPNs' networks never count. A public network is never recorded
(OSIMAGE-9): the owner is asked which network is home, and only the page answers from it until then."""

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
    assert firewall.record_home_networks(Ip()) == ("100.71.4.0/24",)
    assert oct(os.stat(firewall.HOME_FILE).st_mode & 0o777) == "0o644"  # the web process reads it too
    v4, _v6 = firewall.home(onlink=())
    assert v4 == (*firewall.LAN4, "100.71.4.0/24")
    assert firewall.is_home("100.71.4.77", onlink=())
    rules = firewall.ruleset(firewall.state(), onlink=())  # on, nothing ticked: as the image starts
    assert "ip saddr { 10.0.0.0/8, 172.16.0.0/12, 192.168.0.0/16, 100.71.4.0/24 } accept" in rules
    assert "ct status dnat ip saddr != { 10.0.0.0/8, 172.16.0.0/12, 192.168.0.0/16, 100.71.4.0/24 }" in rules


def test_a_public_network_is_never_recorded_the_owner_is_asked_and_only_the_page_answers(image):
    assert firewall.record_home_networks(Ip()) == ("100.71.4.0/24",)
    assert firewall.seen_public() == ("203.0.113.0/28",)
    assert firewall.recorded() == ("100.71.4.0/24",)  # the note is not a home network
    assert not firewall.is_home("203.0.113.14", onlink=()) and not firewall.is_home("203.0.114.1", onlink=())
    q = firewall.home_question()
    assert q["ask"] is True and q["seen"] == ["203.0.113.0/28"] and q["public_home"] == [] and not q["chosen"]
    rules = firewall.ruleset(firewall.state(), onlink=())
    web = "{ 8082, 8443 }" if "8082, 8443" in rules else ""
    page_only = [line for line in rules.splitlines() if "until the owner says which network is home" in line]
    assert len(page_only) == 1 and "ip saddr { 203.0.113.0/28 } tcp dport" in page_only[0]
    assert web == "" or web in page_only[0]
    assert "203.0.113.0/28 } accept" not in rules.replace(page_only[0], "")  # nothing else from it

    st = firewall.set_home([], run=lambda *a, **kw: None)  # only the private networks
    assert st["home_set"] is True and st["home"] == []
    assert firewall.home_question()["ask"] is False
    assert "until the owner says" not in firewall.ruleset(firewall.state(), onlink=())
    assert firewall.home(onlink=())[0] == firewall.LAN4  # the first start's record no longer adds

    firewall.set_home(["203.0.113.0/28", "10.1.0.0/16"], run=lambda *a, **kw: None)  # the owner's own choice
    assert firewall.is_home("203.0.113.14", onlink=()) and firewall.home_question()["home"] == ["203.0.113.0/28"]


def test_a_public_network_recorded_before_stays_with_a_warning_until_the_owner_chooses(image):
    os.makedirs(os.path.dirname(firewall.HOME_FILE))
    with open(firewall.HOME_FILE, "w", encoding="utf-8") as f:
        f.write("# The networks this machine's own ports were on at its first start\n203.0.113.0/28\n100.71.4.0/24\n")
    q = firewall.home_question()
    assert q["public_home"] == ["203.0.113.0/28"] and q["ask"] is False
    assert firewall.is_home("203.0.113.14", onlink=())  # nobody is shut out by the update
    firewall.set_home(["100.71.4.0/24"], run=lambda *a, **kw: None)
    q = firewall.home_question()
    assert q["public_home"] == [] and q["chosen"] and q["home"] == ["100.71.4.0/24"]
    assert not firewall.is_home("203.0.113.14", onlink=())


def test_the_home_the_owner_names_is_checked(image, monkeypatch):
    from backend.errors import SaidError

    for bad in (["0.0.0.0/0"], ["nonsense"], ["127.0.0.0/8"], ["2001:db8::/32"], ["100.64.0.0/10"]):
        with pytest.raises(SaidError) as e:
            firewall.set_home(bad, run=lambda *a, **kw: None)
        assert e.value.text["msg_key"] == "srv.fw_home_bad"
    good, bad = firewall.home_networks(["198.51.100.7/24", "198.51.100.0/24", "192.168.1.0/24", " 100.71.4.0/24 "])
    assert good == ("198.51.100.0/24", "100.71.4.0/24") and bad == []
    assert len(firewall.home_networks([f"198.51.{i}.0/24" for i in range(30)])[0]) == firewall.MAX_HOME
    # a choice kept in the settings is read back through cleaned(), checked again
    assert firewall.cleaned({"home_set": True, "home": ["0.0.0.0/0", "198.51.100.0/24"]})["home"] == ["198.51.100.0/24"]
    assert "home" not in firewall.cleaned({"home": ["198.51.100.0/24"]})  # not chosen: not kept


def test_the_owner_is_not_shut_out_by_a_new_home(image, monkeypatch):
    from backend.errors import SaidError

    loaded = []
    monkeypatch.setattr(firewall, "capability", lambda: (True, ""))
    monkeypatch.setattr(firewall, "apply", lambda st, run=None: loaded.append(st))
    firewall.atomic_write_json(firewall.STATE_FILE, {"enabled": True, "outside": {}})
    with pytest.raises(SaidError):
        firewall.set_home([], asked_from="198.51.100.9")
    assert loaded == []
    st = firewall.set_home(["198.51.100.0/24"], asked_from="198.51.100.9")
    assert loaded == [{**st, "answered": True}] and st["enabled"] is True  # what is kept says nothing of the answer
    # turning a service on later keeps the home the owner chose
    firewall.save(True, {"ssh": True}, run=lambda *a, **kw: None)
    assert firewall.state()["home"] == ["198.51.100.0/24"] and firewall.state()["outside"]["ssh"] is True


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
