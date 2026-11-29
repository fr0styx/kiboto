"""Unit tests for NUMA topology & HugePages / THP auditor."""

from __future__ import annotations

from pathlib import Path

import pytest

from backend.services import host_hugepages


def test_collect_reads_hugepages_thp_and_numa_nodes(tmp_path: Path):
    proc = tmp_path / "proc"
    sys = tmp_path / "sys"
    proc.mkdir()
    (proc / "meminfo").write_text(
        "AnonHugePages:    524288 kB\n"
        "HugePages_Total:      64\n"
        "HugePages_Free:       32\n"
        "HugePages_Rsvd:        4\n"
        "Hugepagesize:       2048 kB\n"
        "badline\n",
        encoding="utf-8",
    )
    thp = sys / "kernel" / "mm" / "transparent_hugepage"
    thp.mkdir(parents=True)
    (thp / "enabled").write_text("[always] madvise never\n", encoding="utf-8")
    (thp / "defrag").write_text("always defer [madvise] never\n", encoding="utf-8")

    n0 = sys / "devices" / "system" / "node" / "node0"
    n0.mkdir(parents=True)
    (n0 / "cpulist").write_text("0-15\n", encoding="utf-8")
    (n0 / "meminfo").write_text(
        "Node 0 MemTotal:       33554432 kB\nNode 0 MemFree:        16777216 kB\n",
        encoding="utf-8",
    )
    (sys / "devices" / "system" / "node" / "other").mkdir()

    res = host_hugepages.collect(proc_root=str(proc), sys_root=str(sys))
    assert res["available"] is True
    assert res["thp_enabled"] == "always"
    assert res["thp_defrag"] == "madvise"
    assert res["hugepages_total"] == 64
    assert res["hugepage_size_kb"] == 2048
    assert res["numa_node_count"] == 1
    assert res["numa_nodes"][0]["cpus"] == "0-15"
    assert "madvise" in res["hint"]

    assert host_hugepages.collect(proc_root=str(tmp_path / "p"), sys_root=str(tmp_path / "s"))["available"] is False
    assert host_hugepages._read_text(str(proc), "../escape") == ""


def test_api_machine_hugepages_ok(client, auth_headers, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(
        host_hugepages,
        "collect",
        lambda: {
            "available": True,
            "thp_enabled": "madvise",
            "thp_defrag": "madvise",
            "hugepages_total": 0,
            "hugepages_free": 0,
            "hugepages_rsvd": 0,
            "hugepage_size_kb": 2048,
            "anon_hugepages_bytes": 1048576,
            "numa_node_count": 1,
            "numa_nodes": [
                {"node": 0, "cpus": "0-7", "mem_total_bytes": 16_000_000_000, "mem_free_bytes": 8_000_000_000}
            ],
            "hint": "",
        },
    )
    r = client.get("/api/system/machine/hugepages", headers=auth_headers)
    assert r.status_code == 200
    body = r.json()
    assert body["thp_enabled"] == "madvise"
    assert body["numa_node_count"] == 1
