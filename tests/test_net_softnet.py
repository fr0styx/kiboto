"""Unit tests for Netfilter conntrack & SoftIRQ packet drop monitor."""

from __future__ import annotations

from pathlib import Path

import pytest

from backend.services import net_softnet


def test_parse_and_collect_softnet_and_conntrack(tmp_path: Path):
    assert net_softnet.parse_softnet_stat("bad\nzzzz 0000 0000\n00000010 00000002 00000005\n") == [
        {"cpu": 2, "processed": 16, "dropped": 2, "time_squeeze": 5}
    ]

    (tmp_path / "net").mkdir(parents=True)
    (tmp_path / "sys" / "net" / "netfilter").mkdir(parents=True)
    (tmp_path / "net" / "softnet_stat").write_text(
        "00001000 00000000 00000001\n00002000 00000003 00000004\n", encoding="utf-8"
    )
    (tmp_path / "sys" / "net" / "netfilter" / "nf_conntrack_count").write_text("9000\n", encoding="utf-8")
    (tmp_path / "sys" / "net" / "netfilter" / "nf_conntrack_max").write_text("10000\n", encoding="utf-8")

    res = net_softnet.collect(str(tmp_path))
    assert res["available"] is True
    assert res["conntrack_pct"] == 90.0
    assert res["total_dropped"] == 3
    assert res["status"] == "attention"
    assert "Conntrack table" in res["hint"]

    # SoftIRQ drop advisory when conntrack is healthy
    (tmp_path / "sys" / "net" / "netfilter" / "nf_conntrack_count").write_text("100\n", encoding="utf-8")
    res2 = net_softnet.collect(str(tmp_path))
    assert res2["status"] == "attention"
    assert "SoftIRQ RX packet drops" in res2["hint"]

    assert net_softnet.collect(str(tmp_path / "missing"))["available"] is False
    assert net_softnet._read_text(str(tmp_path), "../escape") == ""


def test_api_network_softnet_ok(client, auth_headers, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(
        net_softnet,
        "collect",
        lambda: {
            "available": True,
            "conntrack_count": 420,
            "conntrack_max": 262144,
            "conntrack_pct": 0.16,
            "total_dropped": 0,
            "total_time_squeeze": 12,
            "cpu_count": 1,
            "cpus": [{"cpu": 0, "processed": 50000, "dropped": 0, "time_squeeze": 12}],
            "status": "ok",
            "hint": "",
        },
    )
    r = client.get("/api/network/diagnostics/softnet", headers=auth_headers)
    assert r.status_code == 200
    body = r.json()
    assert body["conntrack_count"] == 420
    assert body["cpus"][0]["time_squeeze"] == 12
