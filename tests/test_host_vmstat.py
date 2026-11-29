"""Unit tests for kernel virtual memory, OOM kill & reclaim stall auditor."""

from __future__ import annotations

from pathlib import Path

import pytest

from backend.services import host_vmstat


def test_parse_and_collect_vmstat_with_oom_and_stalls(tmp_path: Path):
    (tmp_path / "sys" / "vm").mkdir(parents=True)
    (tmp_path / "sys" / "vm" / "swappiness").write_text("10\n", encoding="utf-8")
    (tmp_path / "sys" / "vm" / "vfs_cache_pressure").write_text("50\n", encoding="utf-8")
    (tmp_path / "sys" / "vm" / "dirty_ratio").write_text("20\n", encoding="utf-8")
    (tmp_path / "sys" / "vm" / "dirty_background_ratio").write_text("5\n", encoding="utf-8")
    (tmp_path / "vmstat").write_text(
        "oom_kill 2\npgmajfault 150\npswpin 10\npswpout 40\nallocstall_normal 12\nallocstall_movable 8\ncompact_stall 3\nbadline\n",
        encoding="utf-8",
    )

    res = host_vmstat.collect(str(tmp_path))
    assert res["available"] is True
    assert res["oom_kills"] == 2
    assert res["alloc_stalls"] == 20
    assert res["swappiness"] == 10
    assert res["status"] == "attention"
    assert "OOM killer" in res["hint"]

    # High alloc stalls without OOM kills
    (tmp_path / "vmstat").write_text("oom_kill 0\nallocstall_normal 1500\n", encoding="utf-8")
    res2 = host_vmstat.collect(str(tmp_path))
    assert res2["status"] == "attention"
    assert "reclaim stalls" in res2["hint"]

    assert host_vmstat.collect(str(tmp_path / "missing"))["available"] is False
    assert host_vmstat._read_text(str(tmp_path), "../escape") == ""


def test_api_machine_vmstat_ok(client, auth_headers, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(
        host_vmstat,
        "collect",
        lambda: {
            "available": True,
            "oom_kills": 0,
            "alloc_stalls": 5,
            "compact_stalls": 1,
            "major_page_faults": 220,
            "swap_in_pages": 0,
            "swap_out_pages": 0,
            "swappiness": 10,
            "vfs_cache_pressure": 50,
            "dirty_ratio": 20,
            "dirty_background_ratio": 5,
            "status": "ok",
            "hint": "",
        },
    )
    r = client.get("/api/system/machine/vmstat", headers=auth_headers)
    assert r.status_code == 200
    body = r.json()
    assert body["oom_kills"] == 0
    assert body["swappiness"] == 10
