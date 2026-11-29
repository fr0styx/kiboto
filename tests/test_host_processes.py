"""Unit tests for top CPU & memory process inspector (/proc)."""

from __future__ import annotations

from pathlib import Path

import pytest

from backend.services import host_processes


def _make_proc(
    root: Path, pid: int, name: str, state: str, utime: int, stime: int, threads: int, rss_kb: int, cmd: str
) -> None:
    pdir = root / str(pid)
    pdir.mkdir(parents=True, exist_ok=True)
    # 22 fields after (name): state + 10 fields + utime(11) + stime(12) + 4 fields + threads(17) + 3 fields + rss(21)
    rest = [state] + ["0"] * 10 + [str(utime), str(stime)] + ["0"] * 4 + [str(threads)] + ["0"] * 3 + ["10"]
    (pdir / "stat").write_text(f"{pid} ({name}) " + " ".join(rest) + "\n", encoding="utf-8")
    (pdir / "status").write_text(f"Name:\t{name}\nVmRSS:\t{rss_kb} kB\n", encoding="utf-8")
    (pdir / "cmdline").write_bytes(cmd.encode("utf-8"))


def test_collect_sorts_by_memory_and_cpu(tmp_path: Path):
    _make_proc(tmp_path, 101, "python3", "R", 500, 100, 4, 512000, "python3\x00-m\x00uvicorn")
    _make_proc(tmp_path, 202, "ffmpeg", "S", 8000, 2000, 8, 128000, "ffmpeg\x00-i\x00video.mp4")
    _make_proc(tmp_path, 303, "defunct", "Z", 0, 0, 1, 0, "")
    (tmp_path / "self").mkdir()

    by_mem = host_processes.collect(str(tmp_path), sort_by="memory", limit=10)
    assert by_mem["available"] is True
    assert by_mem["total_processes"] == 3
    assert by_mem["running_count"] == 1
    assert by_mem["zombie_count"] == 1
    assert by_mem["processes"][0]["pid"] == 101
    assert by_mem["processes"][0]["rss_bytes"] == 512000 * 1024
    assert by_mem["processes"][0]["command"] == "python3 -m uvicorn"

    by_cpu = host_processes.collect(str(tmp_path), sort_by="cpu", limit=10)
    assert by_cpu["processes"][0]["pid"] == 202
    assert by_cpu["processes"][0]["cpu_seconds"] > by_cpu["processes"][1]["cpu_seconds"]


def test_collect_handles_missing_root(tmp_path: Path):
    res = host_processes.collect(str(tmp_path / "missing"))
    assert res["available"] is False
    assert res["processes"] == []


def test_api_machine_processes_ok(client, auth_headers, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(
        host_processes,
        "collect",
        lambda _root, sort_by, limit: {
            "available": True,
            "total_processes": 1,
            "running_count": 1,
            "zombie_count": 0,
            "sort_by": sort_by,
            "processes": [
                {
                    "pid": 1,
                    "name": "systemd",
                    "command": "/sbin/init",
                    "state": "sleeping",
                    "threads": 1,
                    "rss_bytes": 12_000_000,
                    "cpu_seconds": 14.5,
                }
            ],
        },
    )
    r = client.get("/api/system/machine/processes?sort_by=cpu&limit=20", headers=auth_headers)
    assert r.status_code == 200
    body = r.json()
    assert body["sort_by"] == "cpu"
    assert body["processes"][0]["name"] == "systemd"


def test_parse_edge_cases(tmp_path: Path):
    assert host_processes._parse_stat_line("") is None
    assert host_processes._parse_stat_line("no-parens") is None
    assert host_processes._parse_stat_line("1 (x) S 0") is None
    bad_nums = "1 (x) " + " ".join(["S"] + ["0"] * 10 + ["bad", "0"] + ["0"] * 4 + ["1"] + ["0"] * 3 + ["1"])
    assert host_processes._parse_stat_line(bad_nums) is None
    assert host_processes._parse_vmrss_bytes("VmRSS: notanint kB") is None
    assert host_processes._parse_vmrss_bytes("Name: init") is None
    assert host_processes._clean_cmdline("\x00\x00", "fallback") == "fallback"
    assert host_processes._read_proc_file(str(tmp_path), "../../etc/passwd") == ""

    # Process without status file falls back to rss_pages
    pdir = tmp_path / "404"
    pdir.mkdir()
    rest = ["S"] + ["0"] * 10 + ["10", "5"] + ["0"] * 4 + ["1"] + ["0"] * 3 + ["100"]
    (pdir / "stat").write_text("404 (worker) " + " ".join(rest) + "\n", encoding="utf-8")
    res = host_processes.collect(str(tmp_path))
    assert res["processes"][0]["rss_bytes"] >= 100 * 512
