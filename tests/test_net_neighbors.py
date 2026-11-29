"""Unit tests for network routing table & ARP/NDP neighbor explorer."""

from __future__ import annotations

import json

import pytest

from backend.services import net_neighbors

SAMPLE_ROUTES = json.dumps(
    [
        {
            "dst": "default",
            "gateway": "192.168.1.1",
            "dev": "eth0",
            "protocol": "dhcp",
            "prefsrc": "192.168.1.50",
            "metric": 100,
            "flags": [],
        },
        {
            "dst": "172.17.0.0/16",
            "dev": "docker0",
            "protocol": "kernel",
            "scope": "link",
            "prefsrc": "172.17.0.1",
            "flags": ["linkdown"],
        },
    ]
)

SAMPLE_NEIGH = json.dumps(
    [
        {"dst": "192.168.1.1", "dev": "eth0", "lladdr": "aa:bb:cc:dd:ee:01", "state": ["REACHABLE"]},
        {"dst": "192.168.1.22", "dev": "eth0", "lladdr": "aa:bb:cc:dd:ee:02", "state": ["STALE"]},
        {"dst": "fe80::1", "dev": "eth0", "lladdr": "aa:bb:cc:dd:ee:01", "state": ["STALE"]},
    ]
)


def test_parse_routes_and_neighbors():
    routes = net_neighbors.parse_routes_json(SAMPLE_ROUTES, family="ipv4")
    assert len(routes) == 2
    assert routes[0]["destination"] == "default"
    assert routes[0]["gateway"] == "192.168.1.1"
    assert routes[1]["linkdown"] is True

    neigh = net_neighbors.parse_neighbors_json(SAMPLE_NEIGH)
    assert len(neigh) == 3
    assert neigh[0]["state"] == "REACHABLE"
    assert neigh[0]["mac"] == "aa:bb:cc:dd:ee:01"
    assert any(n["family"] == "ipv6" for n in neigh)


def test_collect_combines_routes_and_neighbors():
    def fake_run(cmd: list[str]) -> tuple[int, str, str]:
        if "neigh" in cmd:
            return 0, SAMPLE_NEIGH, ""
        if "-6" in cmd:
            return 0, "[]", ""
        return 0, SAMPLE_ROUTES, ""

    res = net_neighbors.collect(do=fake_run)
    assert res["available"] is True
    assert res["route_count"] == 2
    assert res["neighbor_count"] == 3
    assert res["reachable_count"] == 1


def test_api_network_neighbors_ok(client, auth_headers, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(
        net_neighbors,
        "collect",
        lambda: {
            "available": True,
            "route_count": 1,
            "neighbor_count": 1,
            "reachable_count": 1,
            "routes": [
                {
                    "family": "ipv4",
                    "destination": "default",
                    "gateway": "192.168.1.1",
                    "interface": "eth0",
                    "protocol": "dhcp",
                    "scope": "",
                    "source": "192.168.1.50",
                    "metric": 100,
                    "linkdown": False,
                }
            ],
            "neighbors": [
                {
                    "ip": "192.168.1.1",
                    "mac": "aa:bb:cc:dd:ee:01",
                    "interface": "eth0",
                    "state": "REACHABLE",
                    "family": "ipv4",
                }
            ],
        },
    )
    r = client.get("/api/network/diagnostics/neighbors", headers=auth_headers)
    assert r.status_code == 200
    body = r.json()
    assert body["route_count"] == 1
    assert body["reachable_count"] == 1


def test_parse_routes_and_neighbors_edge_cases(monkeypatch: pytest.MonkeyPatch):
    assert net_neighbors.parse_routes_json("") == []
    assert net_neighbors.parse_routes_json("bad") == []
    assert net_neighbors.parse_routes_json("{}") == []
    assert net_neighbors.parse_routes_json(json.dumps(["bad", {"dst": ""}])) == []

    assert net_neighbors.parse_neighbors_json("") == []
    assert net_neighbors.parse_neighbors_json("bad") == []
    assert net_neighbors.parse_neighbors_json("{}") == []
    assert net_neighbors.parse_neighbors_json(json.dumps(["bad", {"dst": ""}])) == []

    monkeypatch.setattr(net_neighbors.shutil, "which", lambda _n: None)
    assert net_neighbors.collect()["available"] is False
