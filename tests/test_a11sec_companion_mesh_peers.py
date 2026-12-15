"""A11-SEC-10: on Kiboto Companion an address in 100.64.0.0/10 counts as Tailscale only when the
mesh VPN lists it as one of its devices (owner's safe default, option b). Carriers hand the same
range to their customers, so before, anyone behind the same carrier-grade NAT reached the /dav/ gate
and the iPhone set-up file once the host was on Tailscale. A list that can't be read lets no one in."""

import ipaddress
import json

import pytest

from backend import runtime
from backend.hardware.net import tailscale
from backend.services import firewall, netbird

PEER, STRANGER = "100.101.102.103", "100.64.0.9"


@pytest.fixture
def companion(monkeypatch):
    monkeypatch.setattr(runtime, "in_container", lambda: True)
    monkeypatch.setattr(firewall, "_via_mesh", lambda *_a, **_kw: False)  # Docker's bridge says nothing
    monkeypatch.setattr(
        firewall,
        "host_tailnets",
        lambda *_a, **_kw: [
            ipaddress.ip_network("100.64.0.0/10"),
            ipaddress.ip_network("fd7a:115c:a1e0::/48"),
        ],
    )
    monkeypatch.setattr(netbird, "container", lambda: {"exists": False, "running": False})


def _status(*peers, me="100.100.1.1"):
    doc = {
        "Self": {"TailscaleIPs": [me, "fd7a:115c:a1e0::1"]},
        "Peer": {f"k{i}": {"TailscaleIPs": [ip]} for i, ip in enumerate(peers)},
    }
    return lambda args, timeout=10.0: (0, json.dumps(doc))


def test_only_the_tailnets_own_devices_count(companion, monkeypatch):
    monkeypatch.setattr(tailscale, "_run_tailscale_cmd", _status(PEER))
    assert firewall.came_by_mesh(PEER) is True
    assert firewall.came_by_mesh(STRANGER) is False  # the carrier's other customer
    assert firewall.came_by_mesh("fd7a:115c:a1e0::5") is True  # Tailscale's own range is never shared


def test_a_list_that_cannot_be_read_lets_no_one_in(companion, monkeypatch):
    monkeypatch.setattr(tailscale, "_run_tailscale_cmd", lambda args, timeout=10.0: (1, "failed to connect"))
    assert firewall.came_by_mesh(PEER) is False


def test_netbirds_devices_count_too_and_the_list_is_kept_a_while(companion, monkeypatch):
    asked = []

    def nb(args):
        asked.append(args)
        return 0, json.dumps({"netbirdIp": "100.90.0.1/16", "peers": {"details": [{"netbirdIp": "100.90.0.7"}]}})

    monkeypatch.setattr(tailscale, "_run_tailscale_cmd", lambda args, timeout=10.0: (1, ""))
    monkeypatch.setattr(netbird, "container", lambda: {"exists": True, "running": True})
    monkeypatch.setattr(netbird, "_exec", nb)
    assert firewall.mesh_peer_ips(now=1000.0) == frozenset({"100.90.0.1", "100.90.0.7"})
    assert firewall.mesh_peer_ips(now=1010.0) == frozenset({"100.90.0.1", "100.90.0.7"}) and len(asked) == 1
    firewall.mesh_peer_ips(now=1000.0 + firewall.PEERS_KEEP + 1)
    assert len(asked) == 2  # read again after PEERS_KEEP


def test_kiboto_os_still_reads_the_way_back(monkeypatch):
    monkeypatch.setattr(runtime, "in_container", lambda: False)
    monkeypatch.setattr(firewall, "mesh_peer_ips", lambda **_kw: pytest.fail("not asked on Kiboto OS"))
    monkeypatch.setattr(firewall, "_via_mesh", lambda *_a, **_kw: False)
    assert firewall.came_by_mesh(PEER) is False
