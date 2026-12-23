"""Unit tests for TCP/UDP socket state summary & connection leak monitor."""

from __future__ import annotations

from pathlib import Path

import pytest

from backend.services import net_sockets

SAMPLE_SOCKSTAT = """sockets: used 412
TCP: inuse 18 orphan 2 tw 35 alloc 22 mem 4
UDP: inuse 9 mem 2
"""

SAMPLE_SOCKSTAT6 = """TCP6: inuse 7
UDP6: inuse 4
"""

SAMPLE_TCP = """  sl  local_address rem_address   st tx_queue rx_queue tr tm->when retrnsmt   uid  timeout inode
   0: 00000000:0050 00000000:0000 0A 00000000:00000000 00:00000000 00000000     0        0 1001
   1: 0100007F:1F92 0100007F:C350 01 00000000:00000000 00:00000000 00000000     0        0 1002
   2: 0100007F:1F92 0100007F:C351 06 00000000:00000000 00:00000000 00000000     0        0 1003
"""


def test_parse_and_collect_sockets(tmp_path: Path):
    (tmp_path / "sockstat").write_text(SAMPLE_SOCKSTAT, encoding="utf-8")
    (tmp_path / "sockstat6").write_text(SAMPLE_SOCKSTAT6, encoding="utf-8")
    (tmp_path / "tcp").write_text(SAMPLE_TCP, encoding="utf-8")
    (tmp_path / "tcp6").write_text(SAMPLE_TCP, encoding="utf-8")

    res = net_sockets.collect(str(tmp_path))
    assert res["available"] is True
    assert res["sockets_used"] == 412
    assert res["tcp_total"] == 6
    assert res["udp_total"] == 13
    assert res["states"]["listen"] == 2
    assert res["states"]["established"] == 2
    assert res["states"]["time_wait"] == 2
    assert res["status"] == "ok"


def test_collect_flags_close_wait_and_missing(tmp_path: Path):
    assert net_sockets.collect(str(tmp_path / "missing"))["available"] is False

    cw_lines = ["hdr"] + [f" {i}: 00000000:0050 00000000:0000 08 0:0 0:0 0 0 0 1" for i in range(105)]
    (tmp_path / "tcp").write_text("\n".join(cw_lines) + "\n", encoding="utf-8")
    res = net_sockets.collect(str(tmp_path))
    assert res["status"] == "attention"
    assert "CLOSE_WAIT" in res["hint"]


def test_api_network_sockets_ok(client, auth_headers, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(
        net_sockets,
        "collect",
        lambda: {
            "available": True,
            "sockets_used": 200,
            "tcp_total": 12,
            "udp_total": 5,
            "tcp_orphan": 0,
            "states": {"established": 8, "listen": 4, "time_wait": 0, "close_wait": 0},
            "status": "ok",
            "hint": "",
        },
    )
    r = client.get("/api/network/diagnostics/sockets", headers=auth_headers)
    assert r.status_code == 200
    body = r.json()
    assert body["tcp_total"] == 12
    assert body["states"]["established"] == 8


def test_collect_defaults_to_host_proc_pid1_net(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    import backend.config as cfg

    host_net = tmp_path / "host_proc" / "1" / "net"
    host_net.mkdir(parents=True)
    (host_net / "sockstat").write_text(SAMPLE_SOCKSTAT, encoding="utf-8")
    (host_net / "sockstat6").write_text(SAMPLE_SOCKSTAT6, encoding="utf-8")
    (host_net / "tcp").write_text(SAMPLE_TCP, encoding="utf-8")
    (host_net / "tcp6").write_text("", encoding="utf-8")
    monkeypatch.setattr(cfg, "HOST_PROC", str(tmp_path / "host_proc"))

    res = net_sockets.collect()
    assert res["available"] is True
    assert res["sockets_used"] == 412
    assert res["tcp_total"] == 3
