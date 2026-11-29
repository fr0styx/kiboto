"""Unit tests for open file descriptors & kernel limits auditor."""

from __future__ import annotations

from pathlib import Path

import pytest

from backend.services import host_fd_limits


def test_parse_file_nr_and_collect(tmp_path: Path):
    assert host_fd_limits.parse_file_nr("1200\t0\t1048576") == (1200, 0, 1048576)
    assert host_fd_limits.parse_file_nr("bad") == (0, 0, 0)
    assert host_fd_limits.parse_file_nr("x y z") == (0, 0, 0)

    (tmp_path / "sys" / "fs").mkdir(parents=True)
    (tmp_path / "sys" / "kernel").mkdir(parents=True)
    (tmp_path / "sys" / "fs" / "file-nr").write_text("8500\t0\t10000\n", encoding="utf-8")
    (tmp_path / "sys" / "kernel" / "threads-max").write_text("65536\n", encoding="utf-8")

    (tmp_path / "100").mkdir()  # missing fd dir
    (tmp_path / "102" / "fd").mkdir(parents=True)  # 0 open fds
    p1 = tmp_path / "101"
    (p1 / "fd").mkdir(parents=True)
    (p1 / "comm").write_text("smbd\n", encoding="utf-8")
    for i in range(5):
        (p1 / "fd" / str(i)).write_text("", encoding="utf-8")

    res = host_fd_limits.collect(str(tmp_path), limit=10)
    assert res["available"] is True
    assert res["allocated_fds"] == 8500
    assert res["max_fds"] == 10000
    assert res["usage_pct"] == 85.0
    assert res["threads_max"] == 65536
    assert res["status"] == "attention"
    assert res["top_holders"][0] == {"pid": 101, "name": "smbd", "fd_count": 5}

    missing = host_fd_limits.collect(str(tmp_path / "missing"))
    assert missing["available"] is False
    assert host_fd_limits._scan_top_fd_holders(str(tmp_path / "missing")) == []
    assert host_fd_limits._read_text(str(tmp_path), "../outside") == ""


def test_collect_flags_single_high_holder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    (tmp_path / "sys" / "fs").mkdir(parents=True)
    (tmp_path / "sys" / "fs" / "file-nr").write_text("5000\t0\t100000\n", encoding="utf-8")
    monkeypatch.setattr(
        host_fd_limits,
        "_scan_top_fd_holders",
        lambda _r, limit=15: [{"pid": 77, "name": "leaky", "fd_count": 4500}],
    )
    res = host_fd_limits.collect(str(tmp_path))
    assert res["status"] == "attention"
    assert "leaky" in res["hint"]


def test_api_machine_fd_limits_ok(client, auth_headers, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(
        host_fd_limits,
        "collect",
        lambda _root, limit: {
            "available": True,
            "allocated_fds": 2048,
            "max_fds": 1048576,
            "usage_pct": 0.2,
            "threads_max": 128000,
            "status": "ok",
            "hint": "",
            "top_holders": [{"pid": 100, "name": "uvicorn", "fd_count": 64}],
        },
    )
    r = client.get("/api/system/machine/fd-limits?limit=10", headers=auth_headers)
    assert r.status_code == 200
    body = r.json()
    assert body["allocated_fds"] == 2048
    assert body["top_holders"][0]["name"] == "uvicorn"
